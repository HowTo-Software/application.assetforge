"""``assetforge-mcp``: stdio (a local agent such as Claude Code or Codex starts it) or streamable HTTP (one shared server, bearer-token protected)."""

from __future__ import annotations

import argparse
import hmac
import os
import sys
from pathlib import Path

from .server import Config, build_server


def config_from_env(local: bool) -> Config:
    return Config(url=os.environ.get("ASSETFORGE_URL", "http://127.0.0.1:8000"), username=os.environ.get("ASSETFORGE_USERNAME", "admin"),
                  password=os.environ.get("ASSETFORGE_PASSWORD", ""), public_url=os.environ.get("ASSETFORGE_PUBLIC_URL", ""), download_dir=Path(os.environ.get("ASSETFORGE_MCP_DOWNLOAD_DIR", "assetforge-models")), local=local)


class BearerAuth:
    """ASGI middleware: every request must carry ``Authorization: Bearer <token>`` (constant-time compare). /health stays open for the container check."""

    def __init__(self, app, token: str) -> None:
        self.app, self.token = app, token.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") != "/health":
            given = dict(scope["headers"]).get(b"authorization", b"").removeprefix(b"Bearer ").strip()
            if not hmac.compare_digest(given, self.token):
                await send({"type": "http.response.start", "status": 401, "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body", "body": b'{"error":"missing or wrong bearer token"}'})
                return
        elif scope["type"] == "http":
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"status":"ok"}'})
            return
        await self.app(scope, receive, send)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="assetforge-mcp", description=__doc__)
    p.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8765)
    args = p.parse_args(argv)
    cfg = config_from_env(local=args.transport == "stdio")
    if not cfg.password:
        print("ASSETFORGE_PASSWORD is not set (the MCP server logs in with its own AssetForge user)", file=sys.stderr)
        return 2
    server = build_server(cfg)
    if args.transport == "stdio":
        server.run("stdio")
        return 0
    token = os.environ.get("ASSETFORGE_MCP_TOKEN", "")
    if len(token) < 24:
        print("ASSETFORGE_MCP_TOKEN (at least 24 characters) is required for the HTTP transport", file=sys.stderr)
        return 2
    import uvicorn
    from mcp.server.transport_security import TransportSecuritySettings

    # The bearer token is the guard here (a browser cannot send it, which is what the Host check protects against), so the Host allow-list is
    # off: the server is reached by LAN names/IPs. Stateless: a restart of the container never leaves clients with a dead session id.
    app = server.streamable_http_app(stateless_http=True, transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    uvicorn.run(BearerAuth(app, token), host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
