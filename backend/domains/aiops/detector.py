"""Deterministic threshold-based anomaly detector (SPEC.md Section 3.3).

Detection never uses an LLM. Four deterministic rules evaluate service telemetry:
- error_rate_pct > 3.0
- p95_latency_ms > 2000
- queue_utilization > 80%
- oom_restarts >= 2
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, Field

ERROR_RATE_THRESHOLD_PCT = 3.0
P95_LATENCY_THRESHOLD_MS = 2000.0
QUEUE_UTILIZATION_THRESHOLD_PCT = 80.0
OOM_RESTARTS_THRESHOLD = 2

DEFAULT_QUEUE_CAPACITY = 20
SERVICE_QUEUE_CAPACITY: dict[str, int] = {
    "local-llm-gateway": 20,
}


class AnomalyFinding(BaseModel):
    """Single deterministic threshold violation."""

    rule: str
    metric: str
    observed_value: float | int
    threshold: float | int
    unit: str
    message: str


class ServiceDetectionResult(BaseModel):
    """Aggregated deterministic anomaly evaluation for a service."""

    service_id: str
    is_anomaly: bool
    max_error_rate_pct: float = 0.0
    max_p95_latency_ms: float = 0.0
    max_queue_utilization_pct: float = 0.0
    oom_restarts: int = 0
    findings: list[AnomalyFinding] = Field(default_factory=list)


def count_oom_restarts(error_logs: Sequence[Mapping[str, Any]]) -> int:
    """Count OOMKilled / OOM restart log entries deterministically."""
    count = 0
    for log in error_logs:
        error_code = str(log.get("error_code", "")).upper()
        message = str(log.get("message", "")).lower()
        if "OOM" in error_code or "oomkilled" in message or "oom restart" in message:
            count += 1
    return count


def evaluate_telemetry_thresholds(
    service_id: str,
    metrics_rows: Sequence[Mapping[str, Any]],
    error_logs: Sequence[Mapping[str, Any]] = (),
    *,
    queue_capacity: int | None = None,
) -> ServiceDetectionResult:
    """Evaluate the 4 deterministic anomaly rules against telemetry and OOM logs."""
    cap = queue_capacity or SERVICE_QUEUE_CAPACITY.get(service_id, DEFAULT_QUEUE_CAPACITY)
    if cap <= 0:
        raise ValueError("queue_capacity must be positive")

    max_err = max((float(r["error_rate_pct"]) for r in metrics_rows), default=0.0)
    max_p95 = max((float(r["p95_latency_ms"]) for r in metrics_rows), default=0.0)
    max_queue_depth = max((int(r["queue_depth"]) for r in metrics_rows), default=0)
    max_queue_util = round((max_queue_depth / cap) * 100.0, 2)
    oom_restarts = count_oom_restarts(error_logs)

    findings: list[AnomalyFinding] = []

    if max_err > ERROR_RATE_THRESHOLD_PCT:
        findings.append(
            AnomalyFinding(
                rule="HIGH_ERROR_RATE",
                metric="error_rate_pct",
                observed_value=round(max_err, 2),
                threshold=ERROR_RATE_THRESHOLD_PCT,
                unit="%",
                message=(
                    f"Error rate {max_err:.2f}% exceeds threshold "
                    f"> {ERROR_RATE_THRESHOLD_PCT:.1f}%"
                ),
            )
        )

    if max_p95 > P95_LATENCY_THRESHOLD_MS:
        findings.append(
            AnomalyFinding(
                rule="HIGH_LATENCY",
                metric="p95_latency_ms",
                observed_value=round(max_p95, 2),
                threshold=P95_LATENCY_THRESHOLD_MS,
                unit="ms",
                message=(
                    f"P95 latency {max_p95:.1f}ms exceeds threshold "
                    f"> {P95_LATENCY_THRESHOLD_MS:.0f}ms"
                ),
            )
        )

    if max_queue_util > QUEUE_UTILIZATION_THRESHOLD_PCT:
        findings.append(
            AnomalyFinding(
                rule="QUEUE_SATURATION",
                metric="queue_utilization_pct",
                observed_value=max_queue_util,
                threshold=QUEUE_UTILIZATION_THRESHOLD_PCT,
                unit="%",
                message=(
                    f"Queue utilization {max_queue_util:.1f}% "
                    f"({max_queue_depth}/{cap}) exceeds threshold "
                    f"> {QUEUE_UTILIZATION_THRESHOLD_PCT:.0f}%"
                ),
            )
        )

    if oom_restarts >= OOM_RESTARTS_THRESHOLD:
        findings.append(
            AnomalyFinding(
                rule="OOM_RESTART_LOOP",
                metric="oom_restarts",
                observed_value=oom_restarts,
                threshold=OOM_RESTARTS_THRESHOLD,
                unit="count",
                message=(
                    f"Container OOM restarts ({oom_restarts}) reached threshold "
                    f">= {OOM_RESTARTS_THRESHOLD}"
                ),
            )
        )

    return ServiceDetectionResult(
        service_id=service_id,
        is_anomaly=len(findings) > 0,
        max_error_rate_pct=round(max_err, 2),
        max_p95_latency_ms=round(max_p95, 2),
        max_queue_utilization_pct=max_queue_util,
        oom_restarts=oom_restarts,
        findings=findings,
    )


def detect_service_anomalies(
    conn: sqlite3.Connection,
    service_id: str,
    *,
    recent_points: int = 12,
    queue_capacity: int | None = None,
) -> ServiceDetectionResult:
    """Query recent metrics and error logs for a service and evaluate thresholds."""
    prev_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        metric_rows = [
            dict(row)
            for row in conn.execute(
                """
                SELECT timestamp, rps, error_rate_pct, p95_latency_ms,
                       db_pool_usage_pct, memory_usage_pct, queue_depth
                FROM metrics_timeseries
                WHERE service_id = ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (service_id, recent_points),
            ).fetchall()
        ]
        log_rows = [
            dict(row)
            for row in conn.execute(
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
        conn.row_factory = prev_factory

    return evaluate_telemetry_thresholds(
        service_id=service_id,
        metrics_rows=metric_rows,
        error_logs=log_rows,
        queue_capacity=queue_capacity,
    )


def detect_all_anomalies(
    conn: sqlite3.Connection,
    *,
    recent_points: int = 12,
) -> list[ServiceDetectionResult]:
    """Run deterministic anomaly detection across all registered services."""
    service_ids = [
        row[0]
        for row in conn.execute(
            "SELECT service_id FROM services ORDER BY service_id"
        ).fetchall()
    ]
    return [
        detect_service_anomalies(conn, sid, recent_points=recent_points)
        for sid in service_ids
    ]
