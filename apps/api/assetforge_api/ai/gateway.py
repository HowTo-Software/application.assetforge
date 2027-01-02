"""HTS AI Gateway: the single door of AssetForge to every AI model.

The gateway speaks the OpenAI protocol (``/v1/models``, ``/v1/chat/completions``) and owns keys, budgets, rate limits and fallbacks. AssetForge
only knows its two aliases there (``assetforge-vision`` reads images, ``assetforge`` answers text), so its operator can change the real models
at any time. URL and key come from the environment (``ASSETFORGE_LLM_GATEWAY_URL`` / ``_KEY``); without them the AI features are off.

The key is only held in memory and is never logged or returned. Every failure is a :class:`GatewayError` whose text is safe to show.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger("assetforge.gateway")

NAME = "HTS AI Gateway"
PROVIDER = "hts-gateway"  # how answers and the request history name it
RETRY_STATUS = {429, 500, 502, 503, 504}
RETRY_WAIT_S = 2.0
# models that cannot answer a chat with an image (embeddings, speech, image generation...), when the gateway does not say their mode
NON_CHAT = re.compile(r"embed|rerank|tts|transcri|whisper|speech|image|dall-e|moderation|autocomplete", re.I)
CHAT_MODES = {None, "", "chat", "completion", "responses"}
MODEL_NAME = r"^[A-Za-z0-9._:/@+-]{1,160}$"  # a gateway model name as AssetForge accepts it from the dashboard
_BUDGET = re.compile(r"budget_exceeded|ExceededBudget|budget has been exceeded", re.I)
_CALL_ID = "x-litellm-call-id"  # the gateway kept this header name for existing clients; it is the id shown in its usage page

Image = bytes | tuple[bytes, str]  # raw bytes are re-encoded to a small JPEG; (bytes, mime) is sent as it is


class GatewayError(RuntimeError):
    """The gateway refused or could not answer."""

    kind = "error"

    def __init__(self, message: str, retry_after_s: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


class NotConfigured(GatewayError):
    kind = "off"


class AuthError(GatewayError):
    kind = "auth"


class QuotaError(GatewayError):
    """Rate limit (``retry_after_s``) or a spent budget (``budget``: it renews with its period, not in seconds)."""

    kind = "quota"

    def __init__(self, message: str, retry_after_s: float | None = None, budget: bool = False) -> None:
        super().__init__(message, retry_after_s)
        self.budget = budget


class RequestRejected(GatewayError):
    """HTTP 400: the request itself is wrong (e.g. a schema that is too complex). Waiting does not help."""

    kind = "rejected"


class OutputError(GatewayError):
    """The call worked but the answer is unusable (empty, cut or not JSON)."""

    kind = "output"


class TooLong(OutputError):
    """The answer reached the token limit. The same question would do so again: waiting does not help."""

    kind = "too_long"


@dataclass
class Reply:
    text: str
    model: str
    seconds: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    call_id: str = ""


def configured(settings) -> bool:
    return bool(settings.llm_gateway_configured)


def base_url(url: str) -> str:
    base = url.strip().rstrip("/")
    return base if base.endswith("/v1") else base + "/v1"


def _require(settings) -> None:
    if not configured(settings):
        raise NotConfigured(f"{NAME} não configurado (ASSETFORGE_LLM_GATEWAY_URL / ASSETFORGE_LLM_GATEWAY_KEY)")


def _client(settings, timeout_s: float, transport: httpx.BaseTransport | None) -> httpx.Client:
    return httpx.Client(base_url=base_url(settings.llm_gateway_url), timeout=timeout_s, transport=transport,
                        headers={"Authorization": f"Bearer {settings.llm_gateway_key.strip()}"})


def _failure(r: httpx.Response, what: str) -> GatewayError:
    text = f"{what}: HTTP {r.status_code}: {r.text[:300]}"
    if r.status_code == 429 or (r.status_code in (400, 403) and _BUDGET.search(r.text)):
        after = r.headers.get("retry-after", "")
        return QuotaError(text, float(after) if after.replace(".", "", 1).isdigit() else None, budget=r.status_code != 429)
    if r.status_code in (401, 403):
        return AuthError(f"{what}: chave recusada ({r.status_code}); confira ASSETFORGE_LLM_GATEWAY_KEY")
    if r.status_code == 400:
        return RequestRejected(text)
    return GatewayError(text)


def image_data_url(image: Image, side: int = 1280) -> str:
    """A data URL. Raw bytes become a JPEG no larger than ``side`` pixels (keeps the request small for the gateway and the model behind it)."""
    if isinstance(image, tuple):
        data, mime = image
        return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    from PIL import Image as Pillow

    try:
        with Pillow.open(io.BytesIO(image)) as im:
            im = im.convert("RGB")
            if max(im.size) > side:
                im.thumbnail((side, side))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=88)
    except Exception as exc:  # noqa: BLE001 - any decoder error means "not an image"
        raise RequestRejected(f"imagem ilegível ({type(exc).__name__})") from exc
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def chat(settings, system: str, prompt: str, images: list[Image] | None = None, *, model: str | None = None, max_tokens: int | None = 1024,
         temperature: float = 0.0, response_format: dict | None = None, reasoning_effort: str | None = None, timeout_s: float | None = None,
         transport: httpx.BaseTransport | None = None) -> Reply:
    """One ``chat/completions`` call, with one retry after a short rate limit, a server error or a broken connection."""
    _require(settings)
    model = model or (settings.llm_gateway_vision_model if images else settings.llm_gateway_text_model)
    content: Any = prompt
    if images:
        content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {"url": image_data_url(i)}} for i in images]
    body: dict[str, Any] = {"model": model, "temperature": temperature,
                            "messages": ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": content}]}
    if max_tokens is not None:  # reasoning models spend tokens thinking before they answer
        body["max_tokens"] = max_tokens + settings.llm_gateway_reasoning_tokens
    if response_format:
        body["response_format"] = response_format
    if reasoning_effort:
        body["reasoning_effort"] = reasoning_effort
    what, started = f"gateway {model}", time.monotonic()
    error = GatewayError(what)
    for attempt in (1, 2):
        try:
            with _client(settings, timeout_s or settings.llm_gateway_timeout_s, transport) as client:
                r = client.post("chat/completions", json=body)
        except httpx.HTTPError as exc:
            error, status, call_id = GatewayError(f"{what}: {type(exc).__name__}"), None, ""
        else:
            status, call_id = r.status_code, r.headers.get(_CALL_ID, "")
            if status == 200:
                return _reply(r, model, what, round(time.monotonic() - started, 1), call_id, response_format is not None)
            error = _failure(r, what)
        log.warning("gateway call failed", extra={"model": model, "attempt": attempt, "http_status": status, "kind": error.kind, "call_id": call_id, "err": str(error)})
        if attempt == 2 or (status is not None and status not in RETRY_STATUS) or (error.retry_after_s or 0) > RETRY_WAIT_S:
            break
        time.sleep(RETRY_WAIT_S)
    raise error


def _reply(r: httpx.Response, model: str, what: str, seconds: float, call_id: str, structured: bool) -> Reply:
    try:
        j = r.json()
        choice = j["choices"][0]
        text = str(choice["message"].get("content") or "")
        usage = j.get("usage") or {}
        reply = Reply(text, str(j.get("model") or model), seconds, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0),
                      int(usage.get("total_tokens") or 0), call_id)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise OutputError(f"{what}: resposta inesperada: {r.text[:160]!r}") from exc
    log.info("gateway answered", extra={"model": model, "answered_by": reply.model, "seconds": seconds, "tokens": reply.total_tokens, "call_id": call_id})
    cut = choice.get("finish_reason") == "length"
    if not text.strip():
        raise OutputError(f"{what}: " + ("limite de tokens atingido antes da resposta (aumente ASSETFORGE_LLM_GATEWAY_REASONING_TOKENS)" if cut else "resposta vazia"))
    if cut and structured:
        raise TooLong(f"{what}: a resposta passou do limite de tokens e ficou incompleta")
    return reply


_STRIP = {"minimum", "maximum", "minItems", "maxItems", "pattern", "minLength", "maxLength"}


def simplify_schema(node: Any) -> Any:
    """Some models behind the gateway refuse schemas with too many constraint states: drop numeric/length/pattern limits (the caller
    validates ranges itself)."""
    if isinstance(node, dict):
        return {k: simplify_schema(v) for k, v in node.items() if k not in _STRIP}
    if isinstance(node, list):
        return [simplify_schema(v) for v in node]
    return node


def chat_json(settings, system: str, prompt: str, images: list[Image], schema: dict, *, model: str | None = None,
              max_tokens: int | None = None, reasoning_effort: str | None = None, timeout_s: float | None = None) -> tuple[Any, Reply]:
    """An answer constrained by a JSON Schema, parsed."""
    reply = chat(settings, system, prompt, images, model=model, max_tokens=max_tokens, temperature=0.2, reasoning_effort=reasoning_effort, timeout_s=timeout_s,
                 response_format={"type": "json_schema", "json_schema": {"name": "assetforge", "schema": simplify_schema(schema)}})
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", reply.text.strip())
    try:
        return json.loads(text), reply
    except json.JSONDecodeError as exc:
        raise OutputError(f"o modelo não devolveu JSON válido: {exc}") from exc


def _listing(settings, transport: httpx.BaseTransport | None, *, info: bool = False) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Model names our key may call and, with ``info``, what ``GET /v1/model/info`` knows about them. No tokens are spent."""
    _require(settings)
    try:
        with _client(settings, 5, transport) as client:
            r = client.get("models")
            details = client.get("model/info") if info else None
    except httpx.HTTPError as exc:
        raise GatewayError(f"gateway inacessível ({type(exc).__name__})") from exc
    if r.status_code != 200:
        raise AuthError("chave do gateway recusada") if r.status_code in (401, 403) else GatewayError(f"gateway respondeu HTTP {r.status_code}")
    try:
        names = [str(m["id"]) for m in r.json().get("data", []) if m.get("id")]
    except (ValueError, AttributeError, KeyError, TypeError) as exc:
        raise OutputError("lista de modelos ilegível") from exc
    known: dict[str, dict[str, Any]] = {}
    if details is not None and details.status_code == 200:
        try:
            for m in details.json().get("data", []):
                known.setdefault(str(m.get("model_name")), m.get("model_info") or {})
        except (ValueError, AttributeError, TypeError):
            known = {}
    return list(dict.fromkeys(names)), known


def status(settings, transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """Does the gateway accept our key and offer both aliases?"""
    if not configured(settings):
        return {"configured": False, "ready": False, "reason": f"{NAME} não configurado"}
    wanted = {"vision_model": settings.llm_gateway_vision_model, "text_model": settings.llm_gateway_text_model}
    try:
        names, _ = _listing(settings, transport)
    except GatewayError as exc:
        return {"configured": True, "ready": False, **wanted, "models_missing": [], "reason": str(exc)}
    missing = [m for m in wanted.values() if m not in names]
    return {"configured": True, "ready": not missing, **wanted, "models_missing": missing,
            "reason": f"o gateway não oferece o(s) apelido(s): {', '.join(missing)}" if missing else None}


def models(settings, transport: httpx.BaseTransport | None = None) -> list[dict[str, Any]]:
    """The chat models our key may call, in the gateway's order. ``vision`` is what the gateway says about images (None = it does not say)."""
    names, known = _listing(settings, transport, info=True)
    out = []
    for name in names:
        mode, vision = known.get(name, {}).get("mode"), known.get(name, {}).get("supports_vision")
        if mode not in CHAT_MODES or (mode is None and NON_CHAT.search(name)):
            continue
        out.append({"model": name, "vision": vision if isinstance(vision, bool) else None})
    return out
