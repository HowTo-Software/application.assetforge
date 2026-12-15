"""Thin async client of the AssetForge HTTP API. It logs in with its own (operator) user and renews the token when it expires.

Nothing here knows the database: everything the agents can do is something the dashboard can do, with the same permissions."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import re
from pathlib import Path
from typing import Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError

TERMINAL = {"succeeded", "failed", "cancelled"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024
_REF = re.compile(r"^ref_[0-9a-f]{12}$")


class AssetForgeError(ToolError):
    """A readable failure (never contains credentials). A ToolError, so the agent receives the message instead of a generic error."""


class Client:
    def __init__(self, url: str, username: str, password: str, *, public_url: str = "", timeout: float = 60.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base = url.rstrip("/") + "/api/v1"
        self.public = (public_url or url).rstrip("/") + "/api/v1"  # how the AGENT reaches the API (download links); the server may use an internal name
        self._user, self._password = username, password
        self._token: str | None = None
        self._lock = asyncio.Lock()
        self._http = httpx.AsyncClient(timeout=timeout, transport=transport, follow_redirects=True)

    async def close(self) -> None:
        await self._http.aclose()

    async def _login(self) -> str:
        async with self._lock:
            try:
                r = await self._http.post(f"{self.base}/auth/login", json={"username": self._user, "password": self._password})
            except httpx.HTTPError as exc:
                raise AssetForgeError(f"AssetForge inacessível em {self.base} ({type(exc).__name__})") from exc
            if r.status_code != 200:
                raise AssetForgeError(f"login recusado pelo AssetForge (HTTP {r.status_code}); confira ASSETFORGE_USERNAME / ASSETFORGE_PASSWORD")
            self._token = r.json()["access_token"]
            return self._token

    async def request(self, method: str, path: str, *, retry_auth: bool = True, **kw: Any) -> httpx.Response:
        token = self._token or await self._login()
        try:
            r = await self._http.request(method, f"{self.base}{path}", headers={"Authorization": f"Bearer {token}"}, **kw)
        except httpx.HTTPError as exc:
            raise AssetForgeError(f"AssetForge inacessível ({type(exc).__name__})") from exc
        if r.status_code == 401 and retry_auth:
            self._token = None
            return await self.request(method, path, retry_auth=False, **kw)
        return r

    async def json(self, method: str, path: str, **kw: Any) -> Any:
        r = await self.request(method, path, **kw)
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except ValueError:
                detail = r.text
            raise AssetForgeError(f"{method} {path} -> HTTP {r.status_code}: {str(detail)[:400]}")
        return r.json()

    # ------------------------------------------------------------------ images
    async def upload_reference(self, source: str, *, allow_local_files: bool) -> str:
        """``source`` is an http(s) URL, a ``data:`` URL / raw base64, an existing ``ref_...`` id, or (stdio only) a local file path."""
        source = source.strip()
        if _REF.match(source):
            return source
        if source.startswith(("http://", "https://")):
            try:
                r = await self._http.get(source)
            except httpx.HTTPError as exc:
                raise AssetForgeError(f"não consegui baixar a imagem ({type(exc).__name__})") from exc
            if r.status_code != 200:
                raise AssetForgeError(f"a imagem respondeu HTTP {r.status_code}")
            data = r.content
        elif source.startswith("data:") or (len(source) > 256 and re.fullmatch(r"[A-Za-z0-9+/=\s]+", source)):
            try:
                data = base64.b64decode(source.split(",", 1)[-1], validate=False)
            except (binascii.Error, ValueError) as exc:
                raise AssetForgeError("base64 inválido") from exc
        elif allow_local_files:
            path = Path(source).expanduser()
            if not path.is_file():
                raise AssetForgeError(f"arquivo de imagem não encontrado: {path}")
            data = path.read_bytes()
        else:
            raise AssetForgeError("neste servidor MCP use uma URL http(s) ou a imagem em base64 (caminhos locais só funcionam no modo stdio)")
        if not 0 < len(data) <= MAX_IMAGE_BYTES:
            raise AssetForgeError("a imagem precisa ter de 1 byte a 10 MB")
        out = await self.json("POST", "/references", files={"file": ("reference.png", data, "application/octet-stream")})
        return out["id"]

    # ------------------------------------------------------------------ files
    async def download(self, asset_id: str, name: str, dest: Path, *, version: int | None = None) -> tuple[int, str]:
        """Stream one asset file to ``dest`` (atomic rename) and return (bytes, sha256)."""
        token = self._token or await self._login()
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        digest, size = hashlib.sha256(), 0
        params = {"version": version} if version else {}
        try:
            async with self._http.stream("GET", f"{self.base}/assets/{asset_id}/files/{name}", params=params, headers={"Authorization": f"Bearer {token}"}) as r:
                if r.status_code == 401:
                    self._token = None
                    return await self.download(asset_id, name, dest, version=version)
                if r.status_code != 200:
                    raise AssetForgeError(f"download de {name} falhou (HTTP {r.status_code})")
                with tmp.open("wb") as fh:
                    async for chunk in r.aiter_bytes(1 << 20):
                        fh.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
        except httpx.HTTPError as exc:
            tmp.unlink(missing_ok=True)
            raise AssetForgeError(f"download interrompido ({type(exc).__name__})") from exc
        tmp.replace(dest)
        return size, digest.hexdigest()

    async def download_url(self, asset_id: str, name: str, version: int | None = None) -> tuple[str, int]:
        """Short-lived signed URL for a client that fetches the file itself (remote MCP: the file never passes through the model's context)."""
        tok = await self.json("POST", "/auth/download-token")
        q = f"token={tok['token']}" + (f"&version={version}" if version else "")
        return f"{self.public}/assets/{asset_id}/files/{name}?{q}", int(tok["expires_in"])
