"""Dual-mode AI Ops tools (4 read-only + 1 approval proposal, SPEC.md Section 4.1)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from backend.config import get_settings
from backend.core.agent.approval import ApprovalStateMachine
from backend.core.agent.registry import ToolRegistry
from backend.core.rag.embedder import (
    DualEmbedder,
    EmbeddingError,
    GeminiEmbedder,
    OllamaEmbedder,
)
from backend.core.rag.vector_store import SQLiteVectorStore
from backend.domains.aiops.detector import evaluate_telemetry_thresholds
from backend.domains.aiops.live_clients import LiveClusterClients
from backend.domains.aiops.seed_scenarios import SEED_REFERENCE_TIME

ModeType = Literal["drill", "live"]
ActionType = Literal[
    "ROLLBACK_REQUEST",
    "RATE_LIMIT_ADJUST",
    "FALLBACK_ROUTING",
    "ONCALL_ESCALATION",
]

ALLOWED_TOOL_NAMES: tuple[str, ...] = (
    "get_service_metrics",
    "get_recent_deployments",
    "query_error_logs",
    "search_runbook_rag",
    "propose_incident_action",
)


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    normalized = ts.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


@dataclass
class AIOpsToolContext:
    """Dependencies injected into the 5 AI Ops tools."""

    db_path: Path
    vector_store: SQLiteVectorStore
    dual_embedder: DualEmbedder
    approval_sm: ApprovalStateMachine
    live_clients: LiveClusterClients
    active_provider_getter: Callable[[], str] = field(default=lambda: "ollama")
    default_mode: ModeType = "drill"
    similarity_cutoff: float = 0.75

    def get_active_provider(self) -> str:
        try:
            provider = self.active_provider_getter()
        except Exception:  # noqa: BLE001
            provider = "ollama"
        return provider if provider in ("ollama", "gemini") else "ollama"


def build_default_tool_context(
    *,
    db_path: str | Path | None = None,
    live_clients: LiveClusterClients | None = None,
    active_provider_getter: Callable[[], str] | None = None,
    default_mode: ModeType | None = None,
) -> AIOpsToolContext:
    """Construct an AIOpsToolContext wired from application settings."""
    settings = get_settings()
    resolved_db = Path(db_path or settings.runtime_db_path)
    vector_store = SQLiteVectorStore(
        resolved_db,
        default_cutoff=settings.rag_similarity_cutoff,
    )
    dual_embedder = DualEmbedder(
        ollama=OllamaEmbedder(
            base_url=settings.ollama_base_url,
            model=settings.ollama_embed_model,
        ),
        gemini=GeminiEmbedder(
            api_key=settings.gemini_api_key,
            model=settings.gemini_embed_model,
        ),
    )
    approval_sm = ApprovalStateMachine(resolved_db)
    resolved_live = live_clients or LiveClusterClients(
        prometheus_url=settings.prometheus_url,
        alertmanager_url=settings.alertmanager_url,
        argocd_url=settings.argocd_url,
        timeout_sec=settings.tcp_healthcheck_timeout_sec,
    )
    return AIOpsToolContext(
        db_path=resolved_db,
        vector_store=vector_store,
        dual_embedder=dual_embedder,
        approval_sm=approval_sm,
        live_clients=resolved_live,
        active_provider_getter=active_provider_getter or (lambda: "ollama"),
        default_mode=default_mode or settings.app_mode,
        similarity_cutoff=settings.rag_similarity_cutoff,
    )


# --- Pydantic v2 Tool Argument Schemas ---


class GetServiceMetricsArgs(BaseModel):
    service_id: str = Field(..., min_length=1, description="Target service identifier (e.g., auth-api, checkout-api, product-forecast, platform-backup).")
    window_minutes: int = Field(default=30, ge=1, le=1440, description="Lookback window in minutes.")
    mode: ModeType = Field(default="drill", description="Data source mode: 'drill' (SQLite replay) or 'live' (Prometheus).")


class GetRecentDeploymentsArgs(BaseModel):
    service_id: str = Field(..., min_length=1, description="Target service identifier.")
    lookback_hours: int = Field(default=6, ge=1, le=168, description="Lookback window in hours.")
    mode: ModeType = Field(default="drill", description="Data source mode: 'drill' (SQLite replay) or 'live' (ArgoCD).")


class QueryErrorLogsArgs(BaseModel):
    service_id: str = Field(..., min_length=1, description="Target service identifier.")
    error_code_filter: str | None = Field(default=None, description="Optional error code filter (e.g., ERR_DB_POOL_EXHAUSTED).")
    limit: int = Field(default=20, ge=1, le=100, description="Maximum number of log rows to return.")
    mode: ModeType = Field(default="drill", description="Data source mode: 'drill' (SQLite replay) or 'live' (Alertmanager).")


class SearchRunbookRagArgs(BaseModel):
    query: str = Field(..., min_length=1, description="Concise English technical query matching runbooks/ADRs (e.g., 'auth-api DB connection pool exhaustion rollback').")
    top_k: int = Field(default=4, ge=1, le=10, description="Maximum number of chunks to return.")
    mode: ModeType = Field(default="drill", description="Data source mode ('drill' or 'live'); both search baked runbook_chunks with cutoff=0.75.")


class ProposeIncidentActionArgs(BaseModel):
    incident_id: str = Field(..., min_length=1, description="Incident ID (e.g., INC-101).")
    action_type: ActionType = Field(..., description="Allowed proposal type.")
    summary: str = Field(..., min_length=5, description="Concise justification and proposed action summary.")
    cited_ids: list[str] = Field(
        ...,
        min_length=1,
        description="Mandatory list of evidence IDs (deploy_id, log_id, chunk_id).",
    )

    @field_validator("cited_ids")
    @classmethod
    def _reject_blank_citations(cls, value: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(v.strip() for v in value if isinstance(v, str) and v.strip()))
        if not cleaned:
            raise ValueError(
                "cited_ids must include at least one non-empty evidence ID "
                "(deploy_id, log_id, or chunk_id)."
            )
        return cleaned


# --- Core Implementation Helpers ---


async def _impl_get_service_metrics(
    ctx: AIOpsToolContext,
    service_id: str,
    window_minutes: int = 30,
    mode: ModeType = "drill",
) -> dict[str, Any]:
    if mode == "live":
        return await ctx.live_clients.prometheus.get_service_metrics(
            service_id=service_id,
            window_minutes=window_minutes,
        )

    if not ctx.db_path.exists():
        return {"mode": "drill", "status": "ERROR", "error": f"Database not found: {ctx.db_path}"}

    conn = _connect_readonly(ctx.db_path)
    try:
        svc_row = conn.execute(
            "SELECT service_id, name, tier, owner_team, slo_error_rate, slo_p95_ms "
            "FROM services WHERE service_id = ?",
            (service_id,),
        ).fetchone()
        if svc_row is None:
            return {
                "mode": "drill",
                "status": "NOT_FOUND",
                "error": f"Unknown service_id '{service_id}'.",
            }

        all_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT timestamp, rps, error_rate_pct, p95_latency_ms,
                       db_pool_usage_pct, memory_usage_pct, queue_depth
                FROM metrics_timeseries
                WHERE service_id = ?
                ORDER BY timestamp DESC
                """,
                (service_id,),
            ).fetchall()
        ]
        log_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT log_id, timestamp, level, error_code, message
                FROM error_logs
                WHERE service_id = ?
                ORDER BY timestamp DESC
                LIMIT 50
                """,
                (service_id,),
            ).fetchall()
        ]
    finally:
        conn.close()

    # Anchor Drill Mode windows to deterministic seed reference time (never wall-clock now).
    cutoff_dt = SEED_REFERENCE_TIME - timedelta(minutes=window_minutes)
    filtered = [
        r for r in all_rows if (dt := _parse_iso(r["timestamp"])) is not None and dt >= cutoff_dt
    ]
    rows = filtered if filtered else all_rows

    if not rows:
        return {
            "mode": "drill",
            "status": "OK",
            "service_id": service_id,
            "window_minutes": window_minutes,
            "points_count": 0,
            "summary": {},
        }

    def _avg(key: str) -> float:
        return round(sum(float(r[key]) for r in rows) / len(rows), 2)

    def _max(key: str) -> float:
        return round(max(float(r[key]) for r in rows), 2)

    detection = evaluate_telemetry_thresholds(
        service_id=service_id,
        metrics_rows=rows,
        error_logs=log_rows,
    )
    return {
        "mode": "drill",
        "status": "OK",
        "service_id": service_id,
        "service_name": svc_row["name"],
        "window_minutes": window_minutes,
        "slo": {
            "slo_error_rate": svc_row["slo_error_rate"],
            "slo_p95_ms": svc_row["slo_p95_ms"],
        },
        "points_count": len(rows),
        "summary": {
            "avg_rps": _avg("rps"),
            "max_rps": _max("rps"),
            "avg_error_rate_pct": _avg("error_rate_pct"),
            "max_error_rate_pct": _max("error_rate_pct"),
            "avg_p95_latency_ms": _avg("p95_latency_ms"),
            "max_p95_latency_ms": _max("p95_latency_ms"),
            "avg_db_pool_usage_pct": _avg("db_pool_usage_pct"),
            "max_db_pool_usage_pct": _max("db_pool_usage_pct"),
            "avg_memory_usage_pct": _avg("memory_usage_pct"),
            "max_memory_usage_pct": _max("memory_usage_pct"),
            "avg_queue_depth": _avg("queue_depth"),
            "max_queue_depth": int(max(int(r["queue_depth"]) for r in rows)),
        },
        "latest": rows[0],
        "anomaly_detection": detection.model_dump(),
    }


async def _impl_get_recent_deployments(
    ctx: AIOpsToolContext,
    service_id: str,
    lookback_hours: int = 6,
    mode: ModeType = "drill",
) -> dict[str, Any]:
    if mode == "live":
        return await ctx.live_clients.argocd.get_recent_deployments(
            service_id=service_id,
            lookback_hours=lookback_hours,
        )

    if not ctx.db_path.exists():
        return {"mode": "drill", "status": "ERROR", "error": f"Database not found: {ctx.db_path}"}

    conn = _connect_readonly(ctx.db_path)
    try:
        all_deps = [
            dict(r)
            for r in conn.execute(
                """
                SELECT deploy_id, service_id, version, previous_version,
                       deployed_at, author, change_summary, config_diff
                FROM deployments
                WHERE service_id = ?
                ORDER BY deployed_at DESC
                """,
                (service_id,),
            ).fetchall()
        ]
    finally:
        conn.close()

    cutoff_dt = SEED_REFERENCE_TIME - timedelta(hours=lookback_hours)
    recent = [
        d for d in all_deps if (dt := _parse_iso(d["deployed_at"])) is not None and dt >= cutoff_dt
    ]
    return {
        "mode": "drill",
        "status": "OK",
        "service_id": service_id,
        "lookback_hours": lookback_hours,
        "reference_time": SEED_REFERENCE_TIME.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(recent),
        "deployments": recent,
    }


async def _impl_query_error_logs(
    ctx: AIOpsToolContext,
    service_id: str,
    error_code_filter: str | None = None,
    limit: int = 20,
    mode: ModeType = "drill",
) -> dict[str, Any]:
    if mode == "live":
        return await ctx.live_clients.alertmanager.get_active_alerts(
            service_id=service_id,
            error_code_filter=error_code_filter,
            limit=limit,
        )

    if not ctx.db_path.exists():
        return {"mode": "drill", "status": "ERROR", "error": f"Database not found: {ctx.db_path}"}

    clamped_limit = max(1, min(int(limit), 100))
    conn = _connect_readonly(ctx.db_path)
    try:
        if error_code_filter and error_code_filter.strip():
            pattern = f"%{error_code_filter.strip()}%"
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT log_id, service_id, timestamp, level, error_code, message, trace_sample
                    FROM error_logs
                    WHERE service_id = ? AND UPPER(error_code) LIKE UPPER(?)
                    ORDER BY timestamp DESC
                    LIMIT ?
                    """,
                    (service_id, pattern, clamped_limit),
                ).fetchall()
            ]
        else:
            rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT log_id, service_id, timestamp, level, error_code, message, trace_sample
                    FROM error_logs
                    WHERE service_id = ?
                    ORDER BY timestamp DESC
                    LIMIT ?
                    """,
                    (service_id, clamped_limit),
                ).fetchall()
            ]
    finally:
        conn.close()

    return {
        "mode": "drill",
        "status": "OK",
        "service_id": service_id,
        "error_code_filter": error_code_filter,
        "count": len(rows),
        "logs": rows,
    }


async def _impl_search_runbook_rag(
    ctx: AIOpsToolContext,
    query: str,
    top_k: int = 4,
    mode: ModeType = "drill",
) -> dict[str, Any]:
    active_provider = ctx.get_active_provider()
    embedder = ctx.dual_embedder.select(active_provider)
    counts = ctx.vector_store.count_embeddings()
    populated = counts.get(embedder.provider_name, 0)

    if populated == 0:
        return {
            "mode": mode,
            "status": "OK",
            "provider": embedder.provider_name,
            "vector_column": embedder.vector_column,
            "similarity_cutoff": ctx.similarity_cutoff,
            "count": 0,
            "results": [],
            "note": (
                f"No baked vectors found in '{embedder.vector_column}' "
                f"for provider '{embedder.provider_name}'."
            ),
        }

    try:
        hits = await ctx.vector_store.search(
            query,
            embedder=embedder,
            top_k=top_k,
            similarity_cutoff=ctx.similarity_cutoff,
        )
    except EmbeddingError as exc:
        return {
            "mode": mode,
            "status": "DEGRADED",
            "provider": embedder.provider_name,
            "vector_column": embedder.vector_column,
            "similarity_cutoff": ctx.similarity_cutoff,
            "count": 0,
            "results": [],
            "note": str(exc),
        }

    response: dict[str, Any] = {
        "mode": mode,
        "status": "OK",
        "provider": embedder.provider_name,
        "vector_column": embedder.vector_column,
        "similarity_cutoff": ctx.similarity_cutoff,
        "count": len(hits),
        "results": [h.model_dump() for h in hits],
    }
    if not hits:
        response["note"] = (
            f"No runbook chunks met similarity_cutoff >= {ctx.similarity_cutoff:.2f}; "
            "all low-similarity chunks were excluded to prevent hallucination."
        )
    return response


async def _impl_propose_incident_action(
    ctx: AIOpsToolContext,
    incident_id: str,
    action_type: ActionType,
    summary: str,
    cited_ids: list[str],
) -> dict[str, Any]:
    cleaned_citations = list(
        dict.fromkeys(c.strip() for c in cited_ids if isinstance(c, str) and c.strip())
    )
    if not cleaned_citations:
        raise ValueError("cited_ids must contain at least one non-empty evidence ID.")

    # Verify target incident exists when DB has incidents table populated.
    if ctx.db_path.exists():
        conn = _connect_readonly(ctx.db_path)
        try:
            row = conn.execute(
                "SELECT incident_id, service_id, title FROM incidents WHERE incident_id = ?",
                (incident_id.strip(),),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return {
                "status": "NOT_FOUND",
                "error": f"Incident '{incident_id}' does not exist.",
            }

    ticket = ctx.approval_sm.create_ticket(
        incident_id=incident_id,
        action_type=action_type,
        summary=summary,
        cited_ids=cleaned_citations,
        proposed_payload={
            "incident_id": incident_id.strip(),
            "action_type": action_type,
            "summary": summary.strip(),
            "cited_ids": cleaned_citations,
            "requires_human_approval": True,
        },
    )
    return {
        "status": "CREATED",
        "message": (
            f"Created action ticket {ticket.ticket_id} in PENDING_APPROVAL state. "
            "No infrastructure change has been executed; human on-call approval is required."
        ),
        "ticket": ticket.model_dump(),
    }


# --- Registry Factory ---


def build_aiops_tool_registry(
    context: AIOpsToolContext,
    *,
    force_mode: ModeType | None = None,
) -> ToolRegistry:
    """Register strictly the 5 SPEC.md Section 4.1 AI Ops tools (zero dangerous tools)."""
    registry = ToolRegistry()

    def _effective_mode(requested_mode: ModeType) -> ModeType:
        return force_mode if force_mode is not None else (requested_mode or context.default_mode)

    async def _get_metrics(
        service_id: str,
        window_minutes: int = 30,
        mode: ModeType = "drill",
    ) -> dict[str, Any]:
        return await _impl_get_service_metrics(
            context, service_id, window_minutes=window_minutes, mode=_effective_mode(mode)
        )

    async def _get_deployments(
        service_id: str,
        lookback_hours: int = 6,
        mode: ModeType = "drill",
    ) -> dict[str, Any]:
        return await _impl_get_recent_deployments(
            context, service_id, lookback_hours=lookback_hours, mode=_effective_mode(mode)
        )

    async def _query_logs(
        service_id: str,
        error_code_filter: str | None = None,
        limit: int = 20,
        mode: ModeType = "drill",
    ) -> dict[str, Any]:
        return await _impl_query_error_logs(
            context,
            service_id,
            error_code_filter=error_code_filter,
            limit=limit,
            mode=_effective_mode(mode),
        )

    async def _search_rag(
        query: str,
        top_k: int = 4,
        mode: ModeType = "drill",
    ) -> dict[str, Any]:
        return await _impl_search_runbook_rag(
            context, query, top_k=top_k, mode=_effective_mode(mode)
        )

    async def _propose_action(
        incident_id: str,
        action_type: ActionType,
        summary: str,
        cited_ids: list[str],
    ) -> dict[str, Any]:
        return await _impl_propose_incident_action(
            context,
            incident_id=incident_id,
            action_type=action_type,
            summary=summary,
            cited_ids=cited_ids,
        )

    registry.register(
        name="get_service_metrics",
        description=(
            "Read service telemetry summary (RPS, error rate %, P95 latency ms, DB pool %, "
            "memory %, queue depth) and deterministic anomaly threshold findings."
        ),
        args_model=GetServiceMetricsArgs,
        handler=_get_metrics,
    )
    registry.register(
        name="get_recent_deployments",
        description=(
            "Read recent deployments and config_diff history for a service within lookback_hours "
            "(returns deploy_id, version, previous_version, change_summary, config_diff)."
        ),
        args_model=GetRecentDeploymentsArgs,
        handler=_get_deployments,
    )
    registry.register(
        name="query_error_logs",
        description=(
            "Read recent error logs and stack/trace samples for a service, optionally filtered "
            "by error_code_filter (returns log_id, level, error_code, message, trace_sample)."
        ),
        args_model=QueryErrorLogsArgs,
        handler=_query_logs,
    )
    registry.register(
        name="search_runbook_rag",
        description=(
            "Search baked service runbooks and gitops-infra ADRs via cosine similarity "
            "(strict similarity_cutoff=0.75). Use concise English technical terms."
        ),
        args_model=SearchRunbookRagArgs,
        handler=_search_rag,
    )
    registry.register(
        name="propose_incident_action",
        description=(
            "Draft a PENDING_APPROVAL remediation ticket for human on-call review. "
            "Does NOT modify infrastructure. cited_ids (deploy_id, log_id, chunk_id) is mandatory. "
            "Never call for healthy traffic spikes such as INC-106."
        ),
        args_model=ProposeIncidentActionArgs,
        handler=_propose_action,
        is_write_proposal=True,
    )
    return registry


# --- Direct Module-Level SPEC.md Section 4.1 Functions ---


async def get_service_metrics(
    service_id: str,
    window_minutes: int = 30,
    mode: ModeType = "drill",
) -> dict[str, Any]:
    """SPEC.md 4.1 Tool 1: Read service telemetry metrics summary (drill/live)."""
    return await _impl_get_service_metrics(
        build_default_tool_context(), service_id, window_minutes=window_minutes, mode=mode
    )


async def get_recent_deployments(
    service_id: str,
    lookback_hours: int = 6,
    mode: ModeType = "drill",
) -> dict[str, Any]:
    """SPEC.md 4.1 Tool 2: Read recent deployments and config_diff (drill/live)."""
    return await _impl_get_recent_deployments(
        build_default_tool_context(), service_id, lookback_hours=lookback_hours, mode=mode
    )


async def query_error_logs(
    service_id: str,
    error_code_filter: str | None = None,
    limit: int = 20,
    mode: ModeType = "drill",
) -> dict[str, Any]:
    """SPEC.md 4.1 Tool 3: Read error logs or live Alertmanager alerts (drill/live)."""
    return await _impl_query_error_logs(
        build_default_tool_context(),
        service_id,
        error_code_filter=error_code_filter,
        limit=limit,
        mode=mode,
    )


async def search_runbook_rag(
    query: str,
    top_k: int = 4,
    mode: ModeType = "drill",
) -> dict[str, Any]:
    """SPEC.md 4.1 Tool 4: Cosine-similarity RAG search with cutoff=0.75 (drill/live)."""
    return await _impl_search_runbook_rag(
        build_default_tool_context(), query, top_k=top_k, mode=mode
    )


async def propose_incident_action(
    incident_id: str,
    action_type: ActionType,
    summary: str,
    cited_ids: list[str],
) -> dict[str, Any]:
    """SPEC.md 4.1 Tool 5: Propose a PENDING_APPROVAL ticket requiring non-empty cited_ids."""
    return await _impl_propose_incident_action(
        build_default_tool_context(),
        incident_id=incident_id,
        action_type=action_type,
        summary=summary,
        cited_ids=cited_ids,
    )
