"""LiteLLM gateway: the single door of AssetForge to every AI model.

LiteLLM speaks the OpenAI protocol (``/v1/chat/completions``). AssetForge only knows its own aliases (``assetforge-vision`` for reading images,
``assetforge`` for text); the gateway operator maps them to real models and can change them without touching AssetForge. With a URL and a key
(``ASSETFORGE_LLM_GATEWAY_URL`` / ``_KEY``) the API sends here the image reading, the text planner and the key pool of the spec / review tasks;
without them the AI features are off (there is no other AI path).
The key is only held in memory and is never logged or returned.
"""

from __future__ import annotations

import base64
import io
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from .providers import gateway_base

log = logging.getLogger("assetforge.gateway")

BACKEND = "litellm"  # the pseudo vision service that stands for the gateway in the list of vision AIs
RETRY_STATUS = {429, 500, 502, 503, 504}
ANSWER_TOKENS = {"identify": 900, "analysis": 1400, "house": 1400}
# models that cannot answer a chat with an image (embeddings, speech, image generation...), when the gateway does not say their mode
NON_CHAT = re.compile(r"embed|rerank|tts|transcri|whisper|speech|image|dall-e|moderation|autocomplete", re.I)
CHAT_MODES = {None, "", "chat", "completion", "responses"}
MODEL_NAME = r"^[A-Za-z0-9._:/@+-]{1,160}$"  # a LiteLLM model name as AssetForge accepts it from the panel


class GatewayError(RuntimeError):
    """The gateway refused or could not answer (the message is safe to show: it never contains the key)."""


@dataclass
class Reply:
    text: str
    model: str
    seconds: float
    prompt_tokens: int = 0
    completion_tokens: int = 0


def configured(settings) -> bool:
    return bool(getattr(settings, "llm_gateway_configured", False))


def _base(settings) -> str:
    return gateway_base(settings.llm_gateway_url)


def _headers(settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.llm_gateway_key.strip()}"}


def vision_backends(settings) -> list[str]:
    """The vision AIs: only the gateway (index 0), or none when it is not configured."""
    return [BACKEND] if configured(settings) else []


def image_data_url(data: bytes, side: int = 1280) -> str:
    """Reference image -> JPEG data URL no larger than ``side`` pixels (keeps the request small for the gateway and the model behind it)."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGB")
            if max(im.size) > side:
                im.thumbnail((side, side))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=88)
    except Exception as exc:  # noqa: BLE001 - any decoder error means "not an image"
        raise GatewayError(f"imagem ilegível ({type(exc).__name__})") from exc
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def chat(settings, system: str, prompt: str, images: list[bytes] | None = None, *, model: str | None = None, max_tokens: int = 1024,
         temperature: float = 0.0, response_format: dict | None = None, timeout_s: float | None = None,
         transport: httpx.BaseTransport | None = None) -> Reply:
    """One ``chat/completions`` call. One retry after 429/5xx; every failure becomes a :class:`GatewayError` with a readable reason."""
    if not configured(settings):
        raise GatewayError("gateway LiteLLM não configurado (ASSETFORGE_LLM_GATEWAY_URL / ASSETFORGE_LLM_GATEWAY_KEY)")
    model = model or (settings.llm_gateway_vision_model if images else settings.llm_gateway_text_model)
    content: Any = prompt
    if images:
        content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {"url": image_data_url(b)}} for b in images]
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": content}]
    body: dict[str, Any] = {"model": model, "messages": messages, "temperature": temperature,
                            "max_tokens": max_tokens + settings.llm_gateway_reasoning_tokens}
    if response_format:
        body["response_format"] = response_format
    last = ""
    for attempt in range(2):
        t0 = time.monotonic()
        try:
            with httpx.Client(timeout=timeout_s or settings.llm_gateway_timeout_s, transport=transport) as client:
                r = client.post(f"{_base(settings)}/chat/completions", json=body, headers=_headers(settings))
        except httpx.HTTPError as exc:
            last = f"{type(exc).__name__}"
        else:
            if r.status_code == 200:
                try:
                    j = r.json()
                    choice = j["choices"][0]
                    text = str(choice["message"].get("content") or "")
                except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                    raise GatewayError(f"resposta inesperada do gateway: {r.text[:160]!r}") from exc
                if not text.strip():
                    why = "limite de tokens atingido antes da resposta (aumente ASSETFORGE_LLM_GATEWAY_REASONING_TOKENS)" if choice.get("finish_reason") == "length" else "resposta vazia"
                    raise GatewayError(f"gateway {model}: {why}")
                usage = j.get("usage") or {}
                return Reply(text, str(j.get("model") or model), round(time.monotonic() - t0, 1), int(usage.get("prompt_tokens") or 0),
                             int(usage.get("completion_tokens") or 0))
            last = f"HTTP {r.status_code}: {r.text[:200]}"
            if r.status_code in (401, 403):
                raise GatewayError(f"gateway {model}: chave recusada ({r.status_code}); confira ASSETFORGE_LLM_GATEWAY_KEY")
            if r.status_code not in RETRY_STATUS:
                break
        if attempt == 0:
            time.sleep(2.0)
    log.warning("gateway call failed", extra={"model": model, "err": last})
    raise GatewayError(f"gateway {model}: {last}")


def ask_vision(settings, png: bytes, task: str, timeout_s: float | None = None, transport: httpx.BaseTransport | None = None,
               model: str | None = None) -> dict[str, Any]:
    """Same contract as the local vision service (``{"answer", "seconds", "new_tokens", "model"}``) so the strict parsers do not change.
    ``model``: a LiteLLM model the key lists (None = the ``assetforge-vision`` alias)."""
    from assetforge_vision.identify import SYSTEM_IDENTIFY, USER_IDENTIFY
    from assetforge_vision.prompt import SYSTEM, USER, USER_ANALYSIS

    system, prompt = (SYSTEM_IDENTIFY, USER_IDENTIFY) if task == "identify" else (SYSTEM, USER_ANALYSIS if task == "analysis" else USER)
    reply = chat(settings, system, prompt, [png], model=model, max_tokens=ANSWER_TOKENS.get(task, 1400), timeout_s=timeout_s, transport=transport)
    return {"answer": reply.text, "seconds": reply.seconds, "new_tokens": reply.completion_tokens, "model": reply.model}


def status(settings, transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """Is the gateway reachable with our key, and does it serve our two aliases? (``GET /v1/models``; no tokens are spent)"""
    if not configured(settings):
        return {"configured": False, "ready": False, "reason": "gateway LiteLLM não configurado"}
    try:
        with httpx.Client(timeout=5, transport=transport) as client:
            r = client.get(f"{_base(settings)}/models", headers=_headers(settings))
    except httpx.HTTPError as exc:
        return {"configured": True, "ready": False, "reason": f"gateway inacessível ({type(exc).__name__})"}
    if r.status_code in (401, 403):
        return {"configured": True, "ready": False, "reason": "chave do gateway recusada"}
    if r.status_code != 200:
        return {"configured": True, "ready": False, "reason": f"gateway respondeu HTTP {r.status_code}"}
    try:
        names = {m.get("id") for m in r.json().get("data", [])}
    except (ValueError, AttributeError):
        names = set()
    wanted = [settings.llm_gateway_vision_model, settings.llm_gateway_text_model]
    missing = [m for m in wanted if m not in names]
    return {"configured": True, "ready": not missing, "vision_model": settings.llm_gateway_vision_model, "text_model": settings.llm_gateway_text_model,
            "models_missing": missing, "reason": (f"o gateway não oferece o(s) apelido(s): {', '.join(missing)}" if missing else None)}


def models(settings, transport: httpx.BaseTransport | None = None) -> list[dict[str, Any]]:
    """The LiteLLM models our key may call that can answer a chat (``GET /v1/models``), in the gateway's order.
    ``vision`` comes from ``GET /v1/model/info`` when the gateway knows it (True/False), else None. Raises GatewayError."""
    if not configured(settings):
        raise GatewayError("gateway LiteLLM não configurado")
    try:
        with httpx.Client(timeout=5, transport=transport) as client:
            r = client.get(f"{_base(settings)}/models", headers=_headers(settings))
            info = client.get(f"{_base(settings)}/model/info", headers=_headers(settings))
    except httpx.HTTPError as exc:
        raise GatewayError(f"gateway inacessível ({type(exc).__name__})") from exc
    if r.status_code != 200:
        raise GatewayError("chave do gateway recusada" if r.status_code in (401, 403) else f"gateway respondeu HTTP {r.status_code}")
    try:
        ids = [str(m["id"]) for m in r.json().get("data", []) if m.get("id")]
    except (ValueError, AttributeError, KeyError, TypeError) as exc:
        raise GatewayError("lista de modelos ilegível") from exc
    known: dict[str, dict[str, Any]] = {}
    if info.status_code == 200:
        try:
            for m in info.json().get("data", []):
                mi = m.get("model_info") or {}
                known.setdefault(str(m.get("model_name")), {"mode": mi.get("mode"), "vision": mi.get("supports_vision")})
        except (ValueError, AttributeError, TypeError):
            known = {}
    out = []
    for name in dict.fromkeys(ids):
        k = known.get(name, {})
        if (k.get("mode") not in CHAT_MODES) or (k.get("mode") is None and NON_CHAT.search(name)):
            continue
        out.append({"model": name, "vision": k.get("vision") if isinstance(k.get("vision"), bool) else None})
    return out


class GatewayJobs:
    """In-memory jobs that mimic the local vision service (``vis_<12 hex>`` ids, queued/running/succeeded/failed) so the panel does not change."""

    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()

    def submit(self, settings, png: bytes, task: str, transport: httpx.BaseTransport | None = None) -> str:
        jid = f"vis_{uuid.uuid4().hex[:12]}"
        with self.lock:
            for k in [k for k, j in self.jobs.items() if j["finished"] and time.time() - j["finished"] > 3600]:
                self.jobs.pop(k, None)
            self.jobs[jid] = {"id": jid, "status": "queued", "started": None, "finished": None, "result": None, "error": None}
        threading.Thread(target=self._run, args=(jid, settings, png, task, transport), daemon=True).start()
        return jid

    def _run(self, jid: str, settings, png: bytes, task: str, transport) -> None:
        job = self.jobs[jid]
        job.update(status="running", started=time.time())
        try:
            job["result"] = ask_vision(settings, png, task, transport=transport)
            job["status"] = "succeeded"
        except GatewayError as exc:
            job.update(status="failed", error=str(exc)[:300])
        except Exception as exc:  # noqa: BLE001 - a background thread must never die silently
            job.update(status="failed", error=f"{type(exc).__name__}: {str(exc)[:200]}")
        job["finished"] = time.time()

    def get(self, jid: str) -> dict[str, Any] | None:
        return self.jobs.get(jid)
