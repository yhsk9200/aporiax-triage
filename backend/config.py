"""Application configuration and stateless SQLite runtime initialization."""

from __future__ import annotations

import logging
import os
import shutil
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONTAINER_BAKED_DB = Path("/app/baked/triage_seed.sqlite")
LOCAL_BAKED_DB = PROJECT_ROOT / "baked" / "triage_seed.sqlite"

OLLAMA_MODEL_ALIASES: dict[str, str] = {
    "gemma4": "gemma4:12b",
    "gemma4:latest": "gemma4:12b",
}


def default_baked_db_path() -> str:
    """Return the container baked DB path when present, otherwise the local dev path."""
    if CONTAINER_BAKED_DB.exists():
        return str(CONTAINER_BAKED_DB)
    return str(LOCAL_BAKED_DB)


def resolve_ollama_model(model_name: str) -> str:
    """Map generic model tags like 'gemma4' to the installed local Ollama tag."""
    cleaned = model_name.strip()
    return OLLAMA_MODEL_ALIASES.get(cleaned, cleaned)


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "aporiax-triage"
    app_mode: Literal["drill", "live"] = "drill"

    baked_db_path: str = Field(default_factory=default_baked_db_path)
    runtime_db_path: str = "/tmp/triage_runtime.sqlite"

    # Ollama (Local or Mac Tailscale Metal GPU)
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "gemma4:12b"
    ollama_embed_model: str = "nomic-embed-text"

    # Cloud Gemini Fallback
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_fallback_model: str = "gemini-3.5-flash"
    gemini_embed_model: str = "gemini-embedding-001"

    # Concurrency Queue Gateway & Circuit Breaker
    max_concurrent: int = 3
    max_queue_size: int = 12
    queue_timeout_ms: int = 3000
    tcp_healthcheck_timeout_sec: float = 1.5
    circuit_cooldown_sec: float = 15.0

    # RAG & Agent Loop Guardrails
    rag_similarity_cutoff: float = 0.75
    agent_max_steps: int = 5

    # Public Exposure Security Hardening
    triage_rate_limit_per_ip_per_min: int = 6
    triage_rate_limit_global_per_day: int = 150
    allow_live_load_test: bool = False
    allow_remote_eval_run: bool = False
    expose_internal_endpoints: bool = False

    # Live Cluster Mode Endpoints (ClusterIP defaults)
    prometheus_url: str = (
        "http://platform-monitoring-kube-p-prometheus.platform-monitoring.svc.cluster.local:9090"
    )
    alertmanager_url: str = (
        "http://platform-monitoring-kube-p-alertmanager.platform-monitoring.svc.cluster.local:9093"
    )
    argocd_url: str = "https://argocd-server.argocd.svc.cluster.local"

    @field_validator("ollama_model", mode="before")
    @classmethod
    def _normalize_ollama_model(cls, value: str) -> str:
        if isinstance(value, str):
            return resolve_ollama_model(value)
        return value


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


def init_runtime_db(
    baked_path: str | Path | None = None,
    runtime_path: str | Path | None = None,
    *,
    force: bool = False,
) -> Path:
    """Copy the read-only baked SQLite seed DB to a writable runtime path.

    Preserves the stateless container architecture: the original baked DB is
    never mutated at runtime.
    """
    settings = get_settings()
    src = Path(baked_path or settings.baked_db_path)
    dst = Path(runtime_path or settings.runtime_db_path)

    if not src.exists():
        raise FileNotFoundError(
            f"Baked seed database not found at '{src}'. "
            "Run 'python bake/build_seed_db.py' first."
        )

    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and not force:
        return dst

    # Atomic copy via temp file on the destination filesystem
    tmp_dst = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    shutil.copy2(src, tmp_dst)
    os.replace(tmp_dst, dst)
    logger.info("Initialized writable runtime SQLite DB at %s from %s", dst, src)
    return dst
