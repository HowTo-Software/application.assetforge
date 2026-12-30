"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import timedelta

from assetforge_contract import logs
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import delete, select

from . import __version__, memory, shipment_import
from .ai.vision import VisionJobs
from .config import Settings, get_settings
from .db import Database, utcnow
from .models import ArtProfile, EnrollmentToken, Event, User
from .observability import LogControl, RequestLog
from .routers import ai, assets, auth, diagnostics, jobs, references, shipments, system, uploads, vision, workers
from .scheduler import reap
from .security import LoginThrottle, hash_password, hash_token
from .storage import Storage

log = logging.getLogger("assetforge.api")

DEFAULT_ART_PROFILE = {
    "name": "Premium Stylized",
    "description": "Premium Stylized Low/Mid Poly: modular facades with real openings, trim details, harmonious "
                   "palettes, tiling detail textures. Reference quality: professional urban kits (no copied assets).",
    "data": {"id": "premium-stylized-v1", "styles": ["modern", "classic", "mediterranean", "nordic", "industrial"],
             "default_quality_profile": "stylized_standard", "texture_resolution": 512},
}


def bootstrap(db: Database, settings: Settings) -> None:
    db.create_all()
    with db.session() as s:
        if s.scalar(select(User.id).limit(1)) is None:
            password = settings.admin_password
            if not password:
                if settings.is_production:
                    raise RuntimeError("ASSETFORGE_ADMIN_PASSWORD must be set on first start in production")
                password = "admin-dev-password"
                log.warning("development mode: admin user created with the default dev password")
            s.add(User(username=settings.admin_username, password_hash=hash_password(password), role="admin"))
        if s.execute(select(ArtProfile).where(ArtProfile.name == DEFAULT_ART_PROFILE["name"])).scalar_one_or_none() is None:
            s.add(ArtProfile(**DEFAULT_ART_PROFILE))
        for raw in filter(None, (t.strip() for t in settings.bootstrap_enrollment_tokens.split(","))):
            if len(raw) < 24:
                raise RuntimeError("ASSETFORGE_BOOTSTRAP_ENROLLMENT_TOKENS entries must have at least 24 characters")
            h = hash_token(raw)
            if s.execute(select(EnrollmentToken).where(EnrollmentToken.token_hash == h)).scalar_one_or_none() is None:
                s.add(EnrollmentToken(token_hash=h, label="bootstrap", created_by="bootstrap", expires_at=utcnow() + timedelta(days=30)))
        s.commit()


async def reaper_loop(app: FastAPI) -> None:
    settings: Settings = app.state.settings
    state = app.state.reaper
    state["running"] = True
    grace_until = utcnow() + timedelta(seconds=settings.lease_seconds)  # let workers re-attach after an API restart
    last_prune = utcnow()
    while True:
        try:
            now = utcnow()

            prune = (now - last_prune).total_seconds() > 3600

            def work() -> None:  # in a thread: the event loop keeps answering while the database or the disk is slow
                with app.state.db.session() as s:
                    reap(s, settings, now, allow_abandon=now >= grace_until)
                    if prune:
                        s.execute(delete(Event).where(Event.ts < now - timedelta(days=2)))
                        s.commit()
                if prune:
                    uploads.prune_uploads(app)

            await asyncio.get_running_loop().run_in_executor(None, work)
            if prune:
                last_prune = now
            state.update(last_ok=utcnow(), error="")
        except Exception as exc:  # noqa: BLE001 - the loop must survive transient DB errors
            state["error"] = f"{type(exc).__name__}: {exc}"[:500]
            log.exception("reaper iteration failed")
        await asyncio.sleep(settings.reaper_interval_seconds)


def create_app(settings: Settings | None = None, *, start_reaper: bool = True) -> FastAPI:
    settings = settings or get_settings()
    log_memory = logs.LogMemory()
    logs.setup_logging("assetforge-api", settings.log_level, settings.log_json, log_memory)
    db = Database(settings.database_url, settings.db_pool_size, settings.db_max_overflow, settings.db_pool_timeout)
    secret = settings.resolved_secret()
    bootstrap(db, settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(reaper_loop(app)) if start_reaper else None
        shipment_import.resume_interrupted(app)
        log.info("api started", extra={"version": __version__, "env": settings.env, "database": db.dialect,
                                       "gateway": settings.llm_gateway_configured, "memory": memory.enabled(settings)})
        yield
        if task:
            task.cancel()
        app.state.import_pool.shutdown(wait=False, cancel_futures=True)
        db.dispose()

    app = FastAPI(title="AssetForge API", version=__version__, lifespan=lifespan,
                  description="Self-hosted distributed game asset generation. Integration API for the dashboard, "
                              "workers and AI agents (no arbitrary code or shell execution is exposed).",
                  openapi_url="/api/openapi.json", docs_url="/api/docs", redoc_url=None)
    app.state.settings = settings
    app.state.db = db
    app.state.secret = secret
    app.state.storage = Storage(settings.storage_root)
    app.state.throttle = LoginThrottle(settings.login_max_failures)
    app.state.import_pool = ThreadPoolExecutor(max_workers=max(1, settings.import_workers), thread_name_prefix="import")

    app.state.log_memory = log_memory
    app.state.log_control = LogControl(settings.log_level)
    app.state.reaper = {"running": False, "last_ok": None, "error": ""}
    app.state.vision_jobs = VisionJobs()

    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
                           allow_methods=["*"], allow_headers=["*"], expose_headers=["X-Request-ID"])
    app.add_middleware(RequestLog)  # last added = outermost: it also sees what the others answer
    for r in (auth.router, workers.admin_router, workers.worker_router, jobs.router, assets.router, references.router,
              references.worker_router, uploads.router, shipments.router, system.router, vision.router, ai.router, ai.worker_router,
              diagnostics.router):
        app.include_router(r, prefix="/api/v1")

    if settings.dashboard_dir and settings.dashboard_dir.is_dir():
        app.mount("/assets-ui", StaticFiles(directory=settings.dashboard_dir / "assets"), name="ui-assets") \
            if (settings.dashboard_dir / "assets").is_dir() else None
        index = settings.dashboard_dir / "index.html"

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(404, "API route not found")
            candidate = (settings.dashboard_dir / full_path).resolve()
            if full_path and settings.dashboard_dir.resolve() in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(index)

    return app
