"""What reviewers teach: approvals and rejections go to Memória IA, and come back as experience about similar assets.

Everything goes through the HTS AI Gateway with the key AssetForge already has (``ASSETFORGE_LLM_GATEWAY_URL`` / ``_KEY``); the gateway
holds the Memória IA credential. Off until ``ASSETFORGE_MEMORY_NETWORK`` names the network to use.

Only the category, the engine and numbers are sent: never names, notes, images, files or who reviewed. The answer is advice for people; it
never changes a job, a prompt or a review. If the memory is slow or down, reviews are saved as always and that one lesson is lost.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from .ai.gateway import base_url

log = logging.getLogger("assetforge.memory")

VERDICTS = {"approved": "approved", "rejected": "rejected", "pending": "neutral"}  # back to pending withdraws the earlier verdict


def enabled(settings) -> bool:
    return bool(settings.llm_gateway_configured and settings.memory_network.strip())


def topic(category: str, engine: str) -> list[str]:
    """Experience is grouped by this pair, so it must stay stable."""
    def slug(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")[:40] or "unknown"

    return [f"category:{slug(category)}", f"engine:{slug(engine)}"]


def review_event(settings, asset, version, status: str, revision: int) -> dict[str, Any]:
    # The creation time tells a deleted and re-imported asset, which gets the same id and version numbers again, from the first one
    return {
        "contract": "memoria.event/1", "id": f"assetforge-{asset.id}-v{version.version}-{version.created_at:%Y%m%d%H%M%S%f}",
        "revision": revision, "app": "assetforge",
        "type": "feedback", "network": settings.memory_network.strip(), "topic": topic(asset.category, version.engine or asset.generator_id),
        "outcome": {"metrics": {"triangles": version.triangle_count}},
        "feedback": {"source": "human", "verdict": VERDICTS[status], "reasons": []},
    }


def _post(settings, path: str, body: dict, timeout: float, transport: httpx.BaseTransport | None) -> dict[str, Any]:
    url = base_url(settings.llm_gateway_url).removesuffix("/v1") + "/connectors/memoria/v1" + path
    with httpx.Client(timeout=timeout, transport=transport) as client:
        r = client.post(url, json=body, headers={"Authorization": f"Bearer {settings.llm_gateway_key.strip()}", "X-Memoria-Agent": "assetforge-api"})
    r.raise_for_status()
    return r.json()


def send(settings, event: dict[str, Any], transport: httpx.BaseTransport | None = None) -> bool:
    """Runs after the review was saved and answered. Never raises."""
    try:
        result = _post(settings, "/events", {"events": [event]}, 5.0, transport)["results"][0]
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        log.warning("review not sent to memory", extra={"event": event["id"], "err": type(exc).__name__})
        return False
    if result.get("result") == "rejected":
        log.warning("memory rejected a review", extra={"event": event["id"], "err": result.get("reason")})
        return False
    return True


def query(settings, category: str, engine: str, *, timeout: float = 2.0, transport: httpx.BaseTransport | None = None) -> list[dict[str, Any]]:
    """Asks the memory; raises when it does not answer."""
    words = " ".join(t.split(":", 1)[1] for t in topic(category, engine))
    # Consolidated experience stays a candidate until the network's owner confirms it, so candidates are asked for explicitly.
    items = _post(settings, "/context", {"query": words, "networks": [settings.memory_network.strip()], "budget": 400, "limit": 3,
                                         "candidates": True}, timeout, transport)["items"]
    return [{"summary": str(i["summary"]), "confirmed": i["level"] == "fact"} for i in items]


def experience(settings, category: str, engine: str, transport: httpx.BaseTransport | None = None) -> list[dict[str, Any]]:
    """What past reviews say about this kind of asset; empty when there is nothing yet or the memory does not answer."""
    if not enabled(settings):
        return []
    try:
        return query(settings, category, engine, transport=transport)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        log.info("no experience from memory", extra={"err": type(exc).__name__})
        return []