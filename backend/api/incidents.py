"""FastAPI router for incidents, deterministic anomaly status, MTTR KPIs, and cluster health."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.config import get_settings
from backend.core.agent.approval import ApprovalStateMachine
from backend.domains.aiops.detector import detect_service_anomalies
from backend.domains.aiops.live_clients import LiveClusterClients

router = APIRouter(prefix="/api", tags=["incidents"])

MTTR_TARGET_MIN = 3
RELATED_SERVICES: dict[str, list[str]] = {
    "INC-107": ["platform-backup"],
}


def create_default_live_clients() -> LiveClusterClients:
    """Create read-only Prometheus/Alertmanager/ArgoCD clients from settings."""
    settings = get_settings()
    return LiveClusterClients(
        prometheus_url=settings.prometheus_url,
        alertmanager_url=settings.alertmanager_url,
        argocd_url=settings.argocd_url,
        timeout_sec=settings.tcp_healthcheck_timeout_sec,
    )


def get_live_clients(request: Request) -> LiveClusterClients:
    clients = getattr(request.app.state, "live_clients", None)
    if clients is None:
        clients = create_default_live_clients()
        request.app.state.live_clients = clients
    return clients


def _connect_db() -> sqlite3.Connection:
    db_path = Path(get_settings().runtime_db_path)
    if not db_path.exists():
        raise HTTPException(status_code=503, detail="Runtime SQLite database is not initialized.")
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _sanitize_cluster_status(
    status: dict[str, Any], *, expose_internal: bool
) -> dict[str, Any]:
    """Mask internal cluster component endpoints unless explicitly enabled."""
    if expose_internal:
        return status
    components = status.get("components")
    if not isinstance(components, dict):
        return status
    masked_components = {
        name: (
            {**comp, "endpoint": "in-cluster (masked)"}
            if isinstance(comp, dict)
            else comp
        )
        for name, comp in components.items()
    }
    return {**status, "components": masked_components}


@router.get("/cluster/status")
async def cluster_status(
    clients: LiveClusterClients = Depends(get_live_clients),
) -> dict[str, Any]:
    """Return Live Cluster Mode connectivity badge with Graceful Degradation."""
    settings = get_settings()
    status = await clients.get_cluster_status()
    status["app_mode"] = settings.app_mode
    return _sanitize_cluster_status(
        status, expose_internal=settings.expose_internal_endpoints
    )


@router.get("/live/alerts")
async def list_live_alerts(
    limit: int = Query(default=20, ge=1, le=50, description="Maximum number of active alerts to return."),
    clients: LiveClusterClients = Depends(get_live_clients),
) -> dict[str, Any]:
    """Return filtered active Alertmanager alerts and Watchdog heartbeat status."""
    return await clients.alertmanager.get_active_alerts(limit=limit)


@router.get("/incidents")
async def list_incidents(
    status: str | None = Query(default=None, description="Filter by incident status."),
    severity: str | None = Query(default=None, description="Filter by severity."),
    mode: Literal["drill", "live"] = Query(default="drill", description="Active UI mode."),
    clients: LiveClusterClients = Depends(get_live_clients),
) -> dict[str, Any]:
    """List incidents enriched with service metadata, anomaly detection, and MTTR targets."""
    settings = get_settings()
    db_path = Path(settings.runtime_db_path)
    approval_sm = ApprovalStateMachine(db_path)

    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("i.status = ?")
        params.append(status)
    if severity:
        clauses.append("i.severity = ?")
        params.append(severity)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    conn = _connect_db()
    try:
        rows = conn.execute(
            f"""
            SELECT i.incident_id, i.service_id, i.severity, i.title, i.status,
                   i.detected_at, i.mttr_baseline_min,
                   s.name AS service_name, s.tier, s.owner_team,
                   s.slo_error_rate, s.slo_p95_ms
            FROM incidents i
            JOIN services s ON i.service_id = s.service_id
            {where_sql}
            ORDER BY i.incident_id ASC
            """,
            params,
        ).fetchall()

        incidents: list[dict[str, Any]] = []
        for row in rows:
            detection = detect_service_anomalies(conn, row["service_id"])
            pending_count = len(
                approval_sm.list_tickets(
                    incident_id=row["incident_id"], status="PENDING_APPROVAL"
                )
            )
            incidents.append(
                {
                    "incident_id": row["incident_id"],
                    "service_id": row["service_id"],
                    "service_name": row["service_name"],
                    "tier": row["tier"],
                    "owner_team": row["owner_team"],
                    "severity": row["severity"],
                    "title": row["title"],
                    "status": row["status"],
                    "detected_at": row["detected_at"],
                    "mttr_baseline_min": row["mttr_baseline_min"],
                    "mttr_target_min": MTTR_TARGET_MIN,
                    "slo_error_rate": row["slo_error_rate"],
                    "slo_p95_ms": row["slo_p95_ms"],
                    "related_services": RELATED_SERVICES.get(row["incident_id"], []),
                    "pending_tickets_count": pending_count,
                    "detection": detection.model_dump(),
                }
            )
    finally:
        conn.close()

    baselines = [item["mttr_baseline_min"] for item in incidents]
    avg_baseline = round(sum(baselines) / len(baselines), 1) if baselines else 45.0
    reduction_pct = (
        round(((avg_baseline - MTTR_TARGET_MIN) / avg_baseline) * 100.0, 1)
        if avg_baseline > 0
        else 0.0
    )

    response: dict[str, Any] = {
        "mode": mode,
        "count": len(incidents),
        "mttr_summary": {
            "avg_baseline_min": avg_baseline,
            "target_min": MTTR_TARGET_MIN,
            "estimated_reduction_pct": reduction_pct,
        },
        "incidents": incidents,
    }
    if mode == "live":
        cluster_data = await clients.get_cluster_status()
        response["cluster_status"] = _sanitize_cluster_status(
            cluster_data, expose_internal=settings.expose_internal_endpoints
        )
        response["live_alerts"] = await clients.alertmanager.get_active_alerts(limit=20)
    return response


@router.get("/incidents/{incident_id}")
async def get_incident_detail(
    incident_id: str,
    mode: Literal["drill", "live"] = Query(default="drill"),
    clients: LiveClusterClients = Depends(get_live_clients),
) -> dict[str, Any]:
    """Return full incident telemetry, deployments, error logs, detection, and tickets."""
    settings = get_settings()
    db_path = Path(settings.runtime_db_path)
    approval_sm = ApprovalStateMachine(db_path)

    conn = _connect_db()
    try:
        row = conn.execute(
            """
            SELECT i.incident_id, i.service_id, i.severity, i.title, i.status,
                   i.detected_at, i.mttr_baseline_min,
                   s.name AS service_name, s.tier, s.owner_team,
                   s.slo_error_rate, s.slo_p95_ms
            FROM incidents i
            JOIN services s ON i.service_id = s.service_id
            WHERE i.incident_id = ?
            """,
            (incident_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found.")

        def _fetch_service_bundle(svc_id: str) -> dict[str, Any]:
            metrics_rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT timestamp, rps, error_rate_pct, p95_latency_ms,
                           db_pool_usage_pct, memory_usage_pct, queue_depth
                    FROM metrics_timeseries
                    WHERE service_id = ?
                    ORDER BY timestamp ASC
                    """,
                    (svc_id,),
                ).fetchall()
            ]
            deps = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT deploy_id, service_id, version, previous_version,
                           deployed_at, author, change_summary, config_diff
                    FROM deployments
                    WHERE service_id = ?
                    ORDER BY deployed_at DESC
                    """,
                    (svc_id,),
                ).fetchall()
            ]
            logs = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT log_id, service_id, timestamp, level, error_code, message, trace_sample
                    FROM error_logs
                    WHERE service_id = ?
                    ORDER BY timestamp DESC
                    """,
                    (svc_id,),
                ).fetchall()
            ]
            return {
                "service_id": svc_id,
                "detection": detect_service_anomalies(conn, svc_id).model_dump(),
                "metrics": metrics_rows,
                "deployments": deps,
                "error_logs": logs,
            }

        primary_bundle = _fetch_service_bundle(row["service_id"])
        related_bundles = [
            _fetch_service_bundle(rel_svc)
            for rel_svc in RELATED_SERVICES.get(row["incident_id"], [])
        ]
    finally:
        conn.close()

    tickets = [t.model_dump() for t in approval_sm.list_tickets(incident_id=incident_id)]
    result: dict[str, Any] = {
        "mode": mode,
        "incident": {
            "incident_id": row["incident_id"],
            "service_id": row["service_id"],
            "service_name": row["service_name"],
            "tier": row["tier"],
            "owner_team": row["owner_team"],
            "severity": row["severity"],
            "title": row["title"],
            "status": row["status"],
            "detected_at": row["detected_at"],
            "mttr_baseline_min": row["mttr_baseline_min"],
            "mttr_target_min": MTTR_TARGET_MIN,
            "slo_error_rate": row["slo_error_rate"],
            "slo_p95_ms": row["slo_p95_ms"],
        },
        "detection": primary_bundle["detection"],
        "metrics": primary_bundle["metrics"],
        "deployments": primary_bundle["deployments"],
        "error_logs": primary_bundle["error_logs"],
        "related_services": related_bundles,
        "tickets": tickets,
    }
    if mode == "live":
        cluster_data = await clients.get_cluster_status()
        result["cluster_status"] = _sanitize_cluster_status(
            cluster_data, expose_internal=settings.expose_internal_endpoints
        )
        result["live_alerts"] = await clients.alertmanager.get_active_alerts(
            service_id=row["service_id"], limit=20
        )
    return result
