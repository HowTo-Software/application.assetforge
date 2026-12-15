"""The only AI provider: the LiteLLM gateway (OpenAI protocol, ``/v1/models`` and ``/v1/chat/completions``).

It exposes three operations: list models, test the key, and generate JSON constrained by a JSON Schema from text + images.
Errors are normalised: :class:`QuotaError` (HTTP 429 or a LiteLLM budget that ran out), :class:`AuthError` (401/403), :class:`BadRequestError`
(other 400s) and :class:`ProviderError` (anything else). The key is only held in memory for the duration of a call and never logged.
"""

from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx


class ProviderError(Exception):
    pass


class AuthError(ProviderError):
    pass


class BadRequestError(ProviderError):
    """HTTP 400: the request itself is wrong (e.g. schema too complex). Trying another key will not help and it is not a quota problem."""


class OutputError(ProviderError):
    """The call worked but the answer is unusable (empty / not JSON). Not the key's fault: no cooldown."""


class QuotaError(ProviderError):
    def __init__(self, message: str, retry_after_s: float | None = None, daily: bool = False) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s
        self.daily = daily


@dataclass
class LlmResult:
    data: Any
    text: str
    model: str
    prompt_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0


def _parse_json(text: str | None) -> Any:
    if not text:
        raise OutputError("the model returned an empty answer")
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError as exc:
        raise OutputError(f"the model did not return valid JSON: {exc}") from exc


_STRIP = {"minimum", "maximum", "minItems", "maxItems", "pattern", "minLength", "maxLength"}


def simplify_schema(node: Any) -> Any:
    """Some models behind the gateway (e.g. Gemini) refuse schemas with too many constraint states: drop numeric/length/pattern limits
    (the kit validates ranges itself)."""
    if isinstance(node, dict):
        return {k: simplify_schema(v) for k, v in node.items() if k not in _STRIP}
    if isinstance(node, list):
        return [simplify_schema(v) for v in node]
    return node


_BUDGET = re.compile(r"budget_exceeded|ExceededBudget|budget has been exceeded", re.IGNORECASE)


def gateway_base(url: str) -> str:
    base = url.strip().rstrip("/")
    return base if base.endswith("/v1") else base + "/v1"


class LiteLLMProvider:
    """The LiteLLM gateway. Self-hosted: the gateway enforces its own budgets and rate limits per key.
    The base URL is the gateway's (stored on the key); the model is one of AssetForge's aliases there."""

    kind = "litellm"

    def __init__(self, api_key: str, base_url: str = "", timeout_s: float = 300.0) -> None:
        if not base_url:
            raise ProviderError("the LiteLLM gateway needs its URL")
        self.base = gateway_base(base_url)
        self.http = httpx.Client(timeout=timeout_s, headers={"Authorization": f"Bearer {api_key}"})

    def _check(self, r: httpx.Response) -> None:
        if r.status_code == 429 or (r.status_code in (400, 403) and _BUDGET.search(r.text)):
            ra = r.headers.get("retry-after")
            retry = float(ra) if ra and ra.replace(".", "", 1).isdigit() else None
            raise QuotaError(f"{r.status_code}: {r.text[:200]}", retry, daily=r.status_code != 429)
        if r.status_code in (401, 403):
            raise AuthError(f"{r.status_code}: {r.text[:200]}")
        if r.status_code == 400:
            raise BadRequestError(f"400: {r.text[:300]}")
        if r.status_code >= 400:
            raise ProviderError(f"{r.status_code}: {r.text[:300]}")

    def list_models(self) -> list[dict]:
        try:
            r = self.http.get(f"{self.base}/models")
        except httpx.HTTPError as exc:
            raise ProviderError(f"{type(exc).__name__}") from exc
        self._check(r)
        return [{"name": m.get("id", ""), "display": m.get("id", ""), "input_token_limit": None} for m in r.json().get("data", [])]

    def generate_json(self, model: str, system: str, prompt: str, images: list[tuple[bytes, str]], schema: dict) -> LlmResult:
        content: list[dict] = [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(b).decode()}"}} for b, mime in images]
        content.append({"type": "text", "text": prompt})
        # Reasoning models spend tokens thinking first; the gateway applies its own limits, so no max_tokens is forced here.
        body = {"model": model, "temperature": 0.2, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "assetforge", "schema": simplify_schema(schema)}}}
        t0 = time.monotonic()
        try:
            r = self.http.post(f"{self.base}/chat/completions", json=body)
        except httpx.HTTPError as exc:
            raise ProviderError(f"{type(exc).__name__}") from exc
        self._check(r)
        j = r.json()
        text = (j.get("choices") or [{}])[0].get("message", {}).get("content", "")
        u = j.get("usage") or {}
        return LlmResult(_parse_json(text), text, model, int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0)), int(u.get("total_tokens", 0)),
                         int((time.monotonic() - t0) * 1000))


PROVIDERS = {"litellm": LiteLLMProvider}
MODEL_PREFERENCE = {"litellm": ["assetforge-vision", "assetforge"]}  # AssetForge's own aliases on the gateway; only names the key really lists


def make_provider(kind: str, api_key: str, base_url: str = ""):  # noqa: ANN201
    if kind not in PROVIDERS:
        raise ValueError(f"unknown provider {kind!r} (only the LiteLLM gateway is supported)")
    return PROVIDERS[kind](api_key, base_url)


def pick_model(kind: str, available: list[str]) -> str | None:
    for m in MODEL_PREFERENCE.get(kind, []):
        if m in available:
            return m
    return None
