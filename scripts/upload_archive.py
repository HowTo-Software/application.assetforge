#!/usr/bin/env python
"""Send a large archive (zip / tar.gz ... up to the server's limit, 5 GB by default) to AssetForge in small parallel chunks, then create a shipment.

    python scripts/upload_archive.py remessa.zip --url http://servidor:8000 --user admin --name "Lote do Hank" [--engine auto] [--category prop] [--enqueue]
    (password in the ASSETFORGE_PASSWORD environment variable, or --token <jwt>)

* The file is sliced by bytes (default 8 MiB) and several slices travel at the same time; the archive is not re-compressed.
* Every slice carries its SHA-256 and the server checks it; failed slices are retried with backoff.
* Interrupted? Run the same command again with --resume <upload id>: only the missing slices are sent.
* --whole-hash also sends the SHA-256 of the entire file (one extra sequential read of the file) so the server verifies the final result.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

MIB = 1024 * 1024


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(4 * MIB):
            h.update(block)
    return h.hexdigest()


def send_chunk(client: httpx.Client, base: str, upload_id: str, path: Path, index: int, chunk_size: int, size: int, retries: int) -> int:
    start = index * chunk_size
    with path.open("rb") as f:
        f.seek(start)
        data = f.read(min(chunk_size, size - start))
    headers = {"X-Chunk-SHA256": hashlib.sha256(data).hexdigest(), "Content-Type": "application/octet-stream"}
    for attempt in range(retries + 1):
        try:
            r = client.put(f"{base}/api/v1/uploads/{upload_id}/chunks/{index}", content=data, headers=headers)
            if r.status_code == 200:
                return len(data)
            if r.status_code in (401, 403, 404, 409, 410, 413, 507):  # retrying will not help
                raise SystemExit(f"chunk {index}: HTTP {r.status_code} {r.text[:200]}")
        except httpx.TransportError:
            pass
        time.sleep(min(2 ** attempt, 20))
    raise SystemExit(f"chunk {index} failed after {retries + 1} attempts")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("archive", type=Path)
    ap.add_argument("--url", default=os.environ.get("ASSETFORGE_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--user", default="admin")
    ap.add_argument("--token", default=os.environ.get("ASSETFORGE_TOKEN"))
    ap.add_argument("--name", help="shipment name (default: the file name)")
    ap.add_argument("--chunk-mb", type=int, default=8)
    ap.add_argument("--parallel", type=int, default=4, help="simultaneous chunks (the server allows up to 6)")
    ap.add_argument("--retries", type=int, default=6)
    ap.add_argument("--resume", metavar="UPLOAD_ID", help="continue an interrupted upload of the same file")
    ap.add_argument("--whole-hash", action="store_true", help="also verify the SHA-256 of the whole file on the server")
    ap.add_argument("--engine", default="auto", choices=["auto", "trellis2-gguf", "pixal3d-sv", "pixal3d-mv", "pixal3d-python", "blender-agent"])
    ap.add_argument("--category", choices=["building", "vehicle", "npc", "prop"], help="default category for items the local AI cannot classify")
    ap.add_argument("--no-analyze", action="store_true", help="do not read the images with the local vision model")
    ap.add_argument("--enqueue", action="store_true", help="queue the 3D jobs right after the import (otherwise review the items first)")
    args = ap.parse_args()
    path = args.archive
    if not path.is_file():
        print(f"file not found: {path}", file=sys.stderr)
        return 2
    base = args.url.rstrip("/")
    size = path.stat().st_size
    with httpx.Client(timeout=httpx.Timeout(120, connect=15), limits=httpx.Limits(max_connections=args.parallel + 2)) as client:
        token = args.token
        if not token:
            password = os.environ.get("ASSETFORGE_PASSWORD")
            if not password:
                print("set ASSETFORGE_PASSWORD (or pass --token)", file=sys.stderr)
                return 2
            r = client.post(f"{base}/api/v1/auth/login", json={"username": args.user, "password": password})
            r.raise_for_status()
            token = r.json()["access_token"]
        client.headers["Authorization"] = f"Bearer {token}"

        if args.resume:
            info = client.get(f"{base}/api/v1/uploads/{args.resume}")
            info.raise_for_status()
            info = info.json()
            if info["size"] != size:
                print("the file size differs from the interrupted upload; start a new upload", file=sys.stderr)
                return 2
        else:
            body = {"filename": path.name, "size": size, "chunk_size": args.chunk_mb * MIB}
            if args.whole_hash:
                print("calculating the whole-file SHA-256 ...", flush=True)
                body["sha256"] = file_sha256(path)
            info = client.post(f"{base}/api/v1/uploads", json=body)
            if info.status_code != 201:
                print(f"server refused the upload: {info.status_code} {info.text}", file=sys.stderr)
                return 1
            info = info.json()
        upload_id, chunk_size, total = info["id"], info["chunk_size"], info["total_chunks"]
        todo = sorted(set(range(total)) - set(info.get("received", [])))
        print(f"upload {upload_id}: {size / MIB:.1f} MiB in {total} chunks of {chunk_size // MIB or chunk_size / MIB:g} MiB; {len(todo)} to send", flush=True)

        sent, lock, t0 = 0, threading.Lock(), time.time()
        with ThreadPoolExecutor(max_workers=max(1, min(args.parallel, 6))) as pool:
            futures = [pool.submit(send_chunk, client, base, upload_id, path, i, chunk_size, size, args.retries) for i in todo]
            for fut in as_completed(futures):
                n = fut.result()
                with lock:
                    sent += n
                    rate = sent / max(time.time() - t0, 0.001) / MIB
                    print(f"\r{sent / MIB:8.1f} MiB sent  {rate:6.1f} MiB/s", end="", flush=True)
        print()
        done = client.post(f"{base}/api/v1/uploads/{upload_id}/complete")
        if done.status_code != 200:
            print(f"complete failed: {done.status_code} {done.text}", file=sys.stderr)
            return 1
        print("upload complete and verified", flush=True)

        body = {"name": args.name or path.stem, "upload_id": upload_id, "engine": args.engine, "analyze": not args.no_analyze, "auto_enqueue": args.enqueue}
        if args.category:
            body["default_category"] = args.category
        r = client.post(f"{base}/api/v1/shipments", json=body)
        if r.status_code != 202:
            print(f"could not create the shipment: {r.status_code} {r.text}", file=sys.stderr)
            return 1
        sid = r.json()["id"]
        print(f"shipment {sid} created; it is being extracted/validated on the server (follow it in the dashboard or GET /api/v1/shipments/{sid})")
        while True:
            s = client.get(f"{base}/api/v1/shipments/{sid}", params={"limit": 1}).json()
            p = s.get("progress", {})
            print(f"\r{s['status']:<10} {p.get('assets_done', 0)}/{p.get('assets_total', '?')} assets  {p.get('analysis', '')}        ", end="", flush=True)
            if s["status"] in ("ready", "queued", "failed", "cancelled"):
                break
            time.sleep(2)
        print()
        if s["status"] == "failed":
            print(f"failed: {s.get('error')}", file=sys.stderr)
            return 1
        print("items:", s["item_counts"])
        if s.get("batch"):
            print("queued in batch", s["batch_id"], s["batch"]["counts"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
