"""FastAPI application entrypoint for aporiax-triage."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from backend.api.agent import router as agent_router
from backend.api.eval import router as eval_router
from backend.api.gateway import create_default_gateway, router as gateway_router
from backend.api.incidents import create_default_live_clients, router as incidents_router
from backend.config import get_settings, init_runtime_db

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    """Initialize stateless runtime SQLite database and Model Gateway on startup."""
    settings = get_settings()
    try:
        init_runtime_db(
            baked_path=settings.baked_db_path,
            runtime_path=settings.runtime_db_path,
            force=True,
        )
    except FileNotFoundError as exc:
        logger.warning("Runtime DB initialization skipped at startup: %s", exc)
    app_instance.state.gateway = create_default_gateway()
    app_instance.state.live_clients = create_default_live_clients()
    yield


app = FastAPI(
    title="aporiax-triage",
    version="0.1.0",
    description="AI Ops & Model Serving Incident Triage Agent Platform",
    lifespan=lifespan,
)
app.include_router(gateway_router)
app.include_router(incidents_router)
app.include_router(agent_router)
app.include_router(eval_router)


def _read_db_counts(db_path: Path) -> dict[str, int]:
    """Read lightweight table counts from the runtime SQLite database for /metrics."""
    counts = {
        "incidents_open": 0,
        "incidents_total": 0,
        "runbook_chunks": 0,
        "action_tickets_pending": 0,
        "gateway_requests_total": 0,
        "gateway_fallbacks_total": 0,
    }
    if not db_path.exists():
        return counts

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        counts["incidents_total"] = cur.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
        counts["incidents_open"] = cur.execute(
            "SELECT COUNT(*) FROM incidents WHERE status = 'open'"
        ).fetchone()[0]
        counts["runbook_chunks"] = cur.execute(
            "SELECT COUNT(*) FROM runbook_chunks"
        ).fetchone()[0]
        counts["action_tickets_pending"] = cur.execute(
            "SELECT COUNT(*) FROM action_tickets WHERE status = 'PENDING_APPROVAL'"
        ).fetchone()[0]
        counts["gateway_requests_total"] = cur.execute(
            "SELECT COUNT(*) FROM gateway_request_logs"
        ).fetchone()[0]
        counts["gateway_fallbacks_total"] = cur.execute(
            "SELECT COUNT(*) FROM gateway_request_logs WHERE fallback_triggered = 1"
        ).fetchone()[0]
    except sqlite3.Error as exc:
        logger.debug("Metrics query skipped: %s", exc)
    finally:
        conn.close()
    return counts


@app.get("/healthz")
def healthz() -> dict[str, object]:
    """Kubernetes readiness and liveness probe endpoint."""
    settings = get_settings()
    runtime_ready = Path(settings.runtime_db_path).exists()
    return {
        "status": "ok",
        "app": settings.app_name,
        "mode": settings.app_mode,
        "runtime_db_ready": runtime_ready,
    }


@app.get("/metrics", response_class=PlainTextResponse)
def metrics(request: Request) -> PlainTextResponse:
    """Expose Prometheus text-format metrics for platform scraping."""
    settings = get_settings()
    db_path = Path(settings.runtime_db_path)
    counts = _read_db_counts(db_path)
    lines = [
        "# HELP aporiax_triage_up Application liveness indicator (1 = up).",
        "# TYPE aporiax_triage_up gauge",
        "aporiax_triage_up 1",
        "# HELP aporiax_triage_runtime_db_ready Whether the runtime SQLite DB copy is ready.",
        "# TYPE aporiax_triage_runtime_db_ready gauge",
        f"aporiax_triage_runtime_db_ready {1 if db_path.exists() else 0}",
        "# HELP aporiax_triage_incidents_total Total seeded/tracked incidents.",
        "# TYPE aporiax_triage_incidents_total gauge",
        f"aporiax_triage_incidents_total {counts['incidents_total']}",
        "# HELP aporiax_triage_incidents_open Open incidents count.",
        "# TYPE aporiax_triage_incidents_open gauge",
        f"aporiax_triage_incidents_open {counts['incidents_open']}",
        "# HELP aporiax_triage_runbook_chunks_total Baked runbook and ADR chunks.",
        "# TYPE aporiax_triage_runbook_chunks_total gauge",
        f"aporiax_triage_runbook_chunks_total {counts['runbook_chunks']}",
        "# HELP aporiax_triage_action_tickets_pending Pending human approval tickets.",
        "# TYPE aporiax_triage_action_tickets_pending gauge",
        f"aporiax_triage_action_tickets_pending {counts['action_tickets_pending']}",
        "# HELP aporiax_triage_gateway_requests_total Total LLM gateway requests logged.",
        "# TYPE aporiax_triage_gateway_requests_total counter",
        f"aporiax_triage_gateway_requests_total {counts['gateway_requests_total']}",
        "# HELP aporiax_triage_gateway_fallbacks_total Total LLM gateway fallback events.",
        "# TYPE aporiax_triage_gateway_fallbacks_total counter",
        f"aporiax_triage_gateway_fallbacks_total {counts['gateway_fallbacks_total']}",
    ]
    gateway = getattr(request.app.state, "gateway", None)
    if gateway is not None:
        lines.extend(gateway.get_prometheus_metrics())
    return PlainTextResponse(
        content="\n".join(lines) + "\n",
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


def mount_spa_frontend(app_instance: FastAPI, dist_dir: Path | None = None) -> bool:
    """Mount built React SPA static assets and index.html fallback when frontend/dist exists."""
    resolved_dist = (
        dist_dir or Path(__file__).resolve().parent.parent / "frontend" / "dist"
    ).resolve()
    index_file = resolved_dist / "index.html"
    if not index_file.is_file():
        logger.info("Frontend dist not found at %s; SPA static serving disabled.", resolved_dist)
        return False

    assets_dir = resolved_dist / "assets"
    if assets_dir.is_dir():
        app_instance.mount(
            "/assets",
            StaticFiles(directory=str(assets_dir)),
            name="spa-assets",
        )

    @app_instance.get("/", include_in_schema=False)
    async def spa_index() -> FileResponse:
        return FileResponse(index_file)

    @app_instance.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str) -> FileResponse:
        clean = full_path.lstrip("/")
        if (
            clean == "api"
            or clean.startswith("api/")
            or clean.startswith("assets/")
            or clean in {"healthz", "metrics"}
            or len(clean) > 256
            or "\x00" in clean
        ):
            raise HTTPException(status_code=404, detail="Not Found")

        if clean:
            try:
                candidate = (resolved_dist / clean).resolve()
                if candidate.is_relative_to(resolved_dist) and candidate.is_file():
                    return FileResponse(candidate)
            except OSError as exc:
                raise HTTPException(status_code=404, detail="Not Found") from exc

        return FileResponse(index_file)

    return True


mount_spa_frontend(app)
