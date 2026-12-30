#!/usr/bin/env python3
"""Compare renders with the original reference through the HTS AI Gateway (ASSETFORGE_LLM_GATEWAY_URL and _KEY in the environment). With
--db, inside the API container, the answer is also cached and recorded in AssetForge's history.

    python ai_compare.py --ref ref.png --label "LOD0 15k" --views front_left=a.png front_right=b.png back=c.png aerial=d.png --out result.json [--db]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

for d in ("apps/api", "generators/vision", "packages/asset-contract", "/app/apps/api", "/app/generators/vision", "/app/packages/asset-contract"):
    sys.path.insert(0, d)

from assetforge_api.ai import answers, gateway  # noqa: E402
from assetforge_api.config import get_settings  # noqa: E402
try:
    from assetforge_vision import compare  # noqa: E402
except ImportError:  # running from a bare folder next to compare.py (e.g. a throw-away container)
    import importlib.util

    _spec = importlib.util.spec_from_file_location("compare", Path(__file__).with_name("compare.py"))
    compare = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(compare)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", type=Path, required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--views", nargs="+", required=True, help="name=path ...")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--db", action="store_true", help="cache and record the answer in the AssetForge database")
    ap.add_argument("--extra", default="")
    a = ap.parse_args()
    names, imgs = [], [(a.ref.read_bytes(), "image/png")]
    for v in a.views:
        n, p = v.split("=", 1)
        names.append(n)
        imgs.append((Path(p).read_bytes(), "image/png"))
    prompt = compare.compare_prompt(names, a.label, a.extra)
    started = time.monotonic()
    cached = False
    settings = get_settings()
    try:
        if a.db:
            from assetforge_api.db import Database

            with Database(settings.database_url).session() as db:
                answer = answers.generate_json(db, settings, "asset.visual_review", compare.SYSTEM, prompt, imgs, compare.COMPARE_SCHEMA,
                                               compare.PROMPT_VERSION)
            model, tokens, data, cached = answer.model, answer.total_tokens, answer.data, answer.cached
        else:
            data, reply = gateway.chat_json(settings, compare.SYSTEM, prompt, imgs, compare.COMPARE_SCHEMA)
            model, tokens = settings.llm_gateway_vision_model, reply.total_tokens
    except answers.AiUnavailable as exc:
        print(f"{exc}" + (f" (retry after {exc.retry_at.isoformat()})" if exc.retry_at else ""), file=sys.stderr)
        return 75
    except (answers.AiRejected, gateway.GatewayError) as exc:
        print(exc, file=sys.stderr)
        return 1
    out = {"label": a.label, "model": model, "tokens": tokens, "cached": cached,
           "seconds": round(time.monotonic() - started, 1), **compare.clean(data)}
    a.out.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("label", "overall", "verdict")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
