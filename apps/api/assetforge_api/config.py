"""Runtime configuration (environment variables prefixed ``ASSETFORGE_``)."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ASSETFORGE_", env_file=".env", extra="ignore")

    env: str = "development"  # development | production | test
    log_level: str = Field(default="INFO", pattern="^(DEBUG|INFO|WARNING|ERROR)$")  # DEBUG also logs every request; the Diagnostics page can switch it on for a while
    log_json: bool = False  # one JSON object per line instead of text
    database_url: str = "sqlite:///./data/assetforge.sqlite3"
    storage_root: Path = Path("./data/storage")
    db_pool_size: int = Field(default=20, ge=1, le=200)  # SQL Server connections kept ready; ~10 polling workers + dashboards + uploads need more than the old 5
    db_max_overflow: int = Field(default=20, ge=0, le=200)  # extra connections allowed during a burst
    db_pool_timeout: int = Field(default=30, ge=1, le=300)  # seconds a request waits for a free connection before failing
    secret_key: str = ""
    admin_username: str = "admin"
    admin_password: str = ""
    access_token_minutes: int = 12 * 60
    download_token_seconds: int = 600
    cors_origins: str = ""  # comma separated; empty = same-origin only

    max_upload_mb: int = 0  # 0 = no cap on a worker's artifact upload (it is streamed to disk); set a number only to protect a small disk
    max_batch_jobs: int = 1000
    lease_seconds: int = 60
    cancel_grace_seconds: int = 300  # a running job asked to cancel that the worker has not stopped by then is marked cancelled anyway
    heartbeat_seconds: int = 10
    worker_offline_seconds: int = 45
    reaper_interval_seconds: float = 5.0
    retry_backoff_seconds: int = 10
    default_max_attempts: int = 3
    enrollment_token_hours: int = 24
    login_max_failures: int = 8

    cpu3d_cores: int = 12  # cores reserved per CPU image-to-3D job
    cpu3d_ram_mb: int = 16384  # RAM reserved per CPU image-to-3D job (calibrate with the benchmark)
    ai_vram_mb: int = 7000  # VRAM reserved per generative job (A750 8 GB: calibrate after validation)
    max_reference_mb: int = 10
    # Large shipments (archives of reference images): chunked, resumable upload + safe extraction + queue. Defaults protect a shared host (see docs/SHIPMENTS.md).
    max_archive_gb: float = 5.0  # per archive file
    upload_chunk_mb: int = 8  # default chunk size offered to clients (stays under typical 100 MB proxy body limits)
    upload_max_chunk_mb: int = 64
    upload_session_hours: int = 72  # incomplete uploads older than this are deleted
    import_max_files: int = 100_000  # members per archive
    import_max_uncompressed_gb: float = 20.0  # sum of declared member sizes (zip-bomb guard)
    import_workers: int = 1  # extraction/validation threads in the API process
    import_nice: int = 19  # OS niceness of those threads (Linux); keeps the API host responsive
    # read-only folders the API may import from, "name=/path" comma separated (e.g. "clone-z=/data/sources/clone-z": a NAS folder
    # connected by scripts/ops/add-nas-source.ps1; one right under /data/sources must be a mount). Empty = folder import off.
    import_sources: str = ""
    import_max_mesh_mb: int = 1024  # a bigger mesh file in a source folder is skipped
    # "auto": folder-import meshes become import.mesh jobs for the CPU workers when one that offers it is online (else they are
    # converted in the API process, as with "off")
    import_offload: str = Field(default="auto", pattern="^(auto|off)$")
    import_min_free_gb: float = 10.0  # refuse an upload/extraction if the storage disk would drop below this
    # comma-separated one-time worker enrollment tokens created at startup (single-node installs: no manual dashboard step)
    bootstrap_enrollment_tokens: str = ""
    gpu_max_parallel: int = Field(default=4, ge=1, le=16)  # most jobs at once on ONE GPU worker; the memory admission and the throughput governor decide how many really run
    # HTS AI Gateway (OpenAI protocol): the ONLY way to the AI. Without URL + key the AI features are off. AssetForge only knows its own aliases;
    # the gateway owns keys, budgets, limits and fallbacks, and decides which real model answers.
    llm_gateway_url: str = ""  # e.g. http://gateway-host:4000
    llm_gateway_key: str = Field(default="", repr=False)  # AssetForge's own key on the gateway (secret)
    llm_gateway_vision_model: str = "assetforge-vision"
    llm_gateway_text_model: str = "assetforge"
    llm_gateway_timeout_s: float = Field(default=300.0, ge=5.0, le=900.0)
    llm_gateway_reasoning_tokens: int = Field(default=3072, ge=0, le=32768)  # added to every answer budget: reasoning models think first
    # Memória IA through the same gateway and key: reviews become experience about similar assets (assetforge_api/memory.py). Empty = off.
    memory_network: str = ""

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, v: str) -> str:
        return str(v).upper()

    @property
    def llm_gateway_configured(self) -> bool:
        return bool(self.llm_gateway_url.strip() and self.llm_gateway_key.strip())

    dashboard_dir: Path | None = Field(default=None, description="Serve a built dashboard from this folder")

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    def resolved_secret(self) -> str:
        if self.secret_key:
            return self.secret_key
        if self.is_production:
            raise RuntimeError("ASSETFORGE_SECRET_KEY must be set in production")
        return _ephemeral_secret()


@lru_cache(maxsize=1)
def _ephemeral_secret() -> str:
    return secrets.token_urlsafe(48)


def get_settings() -> Settings:
    return Settings()
