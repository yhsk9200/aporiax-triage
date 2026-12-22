"""Unit tests for Session 1: SQLite 8-table schema, 7 seed scenarios, detector, baking, and FastAPI skeleton."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import init_runtime_db, resolve_ollama_model
from backend.domains.aiops.detector import (
    detect_all_anomalies,
    detect_service_anomalies,
    evaluate_telemetry_thresholds,
)
from backend.domains.aiops.seed_scenarios import load_seed_scenarios
from backend.main import app
from bake.build_seed_db import collect_runbook_chunks, populate_database

EXPECTED_TABLES_AND_COLUMNS: dict[str, set[str]] = {
    "services": {"service_id", "name", "tier", "owner_team", "slo_error_rate", "slo_p95_ms"},
    "incidents": {
        "incident_id",
        "service_id",
        "severity",
        "title",
        "status",
        "detected_at",
        "mttr_baseline_min",
    },
    "metrics_timeseries": {
        "id",
        "service_id",
        "timestamp",
        "rps",
        "error_rate_pct",
        "p95_latency_ms",
        "db_pool_usage_pct",
        "memory_usage_pct",
        "queue_depth",
    },
    "deployments": {
        "deploy_id",
        "service_id",
        "version",
        "previous_version",
        "deployed_at",
        "author",
        "change_summary",
        "config_diff",
    },
    "error_logs": {
        "log_id",
        "service_id",
        "timestamp",
        "level",
        "error_code",
        "message",
        "trace_sample",
    },
    "runbook_chunks": {
        "chunk_id",
        "doc_id",
        "title",
        "section",
        "content",
        "embedding_ollama_json",
        "embedding_gemini_json",
    },
    "action_tickets": {
        "ticket_id",
        "incident_id",
        "action_type",
        "proposed_payload_json",
        "rationale",
        "cited_ids_json",
        "status",
        "reviewer_note",
        "created_at",
        "decided_at",
    },
    "gateway_request_logs": {
        "request_id",
        "provider",
        "model",
        "queue_wait_ms",
        "ttft_ms",
        "total_latency_ms",
        "tokens_per_sec",
        "tool_calls_count",
        "fallback_triggered",
        "status",
        "created_at",
    },
}


@pytest.fixture()
def seeded_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    populate_database(conn, dry_run=True, skip_gemini=True)
    yield conn
    conn.close()


def test_schema_eight_tables_and_columns(seeded_conn: sqlite3.Connection) -> None:
    tables = {
        row[0]
        for row in seeded_conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    }
    assert tables == set(EXPECTED_TABLES_AND_COLUMNS.keys())

    for table, expected_cols in EXPECTED_TABLES_AND_COLUMNS.items():
        cols = {
            row[1]
            for row in seeded_conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        assert cols == expected_cols, f"Column mismatch in table {table}"


def test_seven_incidents_and_services_integrity(seeded_conn: sqlite3.Connection) -> None:
    incident_rows = seeded_conn.execute(
        "SELECT incident_id, service_id, severity, status FROM incidents ORDER BY incident_id"
    ).fetchall()
    incident_ids = [r[0] for r in incident_rows]
    assert incident_ids == [f"INC-{i}" for i in range(101, 108)]

    service_ids = {
        r[0]
        for r in seeded_conn.execute("SELECT service_id FROM services").fetchall()
    }
    assert {
        "auth-api",
        "local-llm-gateway",
        "sso-gateway",
        "report-worker",
        "partner-api-gw",
        "checkout-api",
        "product-forecast",
        "platform-backup",
    }.issubset(service_ids)

    # Every service has metrics and deployments
    for sid in service_ids:
        m_cnt = seeded_conn.execute(
            "SELECT COUNT(*) FROM metrics_timeseries WHERE service_id = ?", (sid,)
        ).fetchone()[0]
        d_cnt = seeded_conn.execute(
            "SELECT COUNT(*) FROM deployments WHERE service_id = ?", (sid,)
        ).fetchone()[0]
        assert m_cnt >= 3, f"Missing metrics for {sid}"
        assert d_cnt >= 1, f"Missing deployment for {sid}"

    # INC-105 has RATE_LIMIT_PER_MIN diff and INC-106 has zero error logs
    diff_105 = seeded_conn.execute(
        "SELECT config_diff FROM deployments WHERE service_id = 'partner-api-gw'"
    ).fetchone()[0]
    assert "RATE_LIMIT_PER_MIN" in diff_105

    checkout_errs = seeded_conn.execute(
        "SELECT COUNT(*) FROM error_logs WHERE service_id = 'checkout-api'"
    ).fetchone()[0]
    assert checkout_errs == 0

    # INC-107 includes ForecastModelDrift & PlatformBackupStale logs
    inc107_codes = {
        r[0]
        for r in seeded_conn.execute(
            "SELECT error_code FROM error_logs WHERE service_id IN ('product-forecast', 'platform-backup')"
        ).fetchall()
    }
    assert {"ERR_FORECAST_MODEL_DRIFT", "ERR_PLATFORM_BACKUP_STALE"}.issubset(inc107_codes)


def test_detector_four_thresholds_and_boundaries() -> None:
    # At exact threshold boundaries -> NOT triggered
    at_boundary = evaluate_telemetry_thresholds(
        service_id="test-svc",
        metrics_rows=[
            {
                "error_rate_pct": 3.0,
                "p95_latency_ms": 2000.0,
                "queue_depth": 16,  # 16/20 = 80.0%
            }
        ],
        error_logs=[{"error_code": "ERR_OOM_KILLED", "message": "OOMKilled #1"}],
        queue_capacity=20,
    )
    assert at_boundary.is_anomaly is False
    assert at_boundary.findings == []

    # Exceeding all 4 thresholds -> all 4 rules trigger
    breached = evaluate_telemetry_thresholds(
        service_id="test-svc",
        metrics_rows=[
            {
                "error_rate_pct": 3.1,
                "p95_latency_ms": 2001.0,
                "queue_depth": 17,  # 17/20 = 85.0%
            }
        ],
        error_logs=[
            {"error_code": "ERR_OOM_KILLED", "message": "OOMKilled #1"},
            {"error_code": "ERR_OOM_KILLED", "message": "OOMKilled #2"},
        ],
        queue_capacity=20,
    )
    assert breached.is_anomaly is True
    assert {f.rule for f in breached.findings} == {
        "HIGH_ERROR_RATE",
        "HIGH_LATENCY",
        "QUEUE_SATURATION",
        "OOM_RESTART_LOOP",
    }


def test_detector_on_seeded_scenarios_prevents_inc106_false_positive(
    seeded_conn: sqlite3.Connection,
) -> None:
    results = {r.service_id: r for r in detect_all_anomalies(seeded_conn)}

    # INC-101 auth-api: error rate & latency
    assert results["auth-api"].is_anomaly is True
    assert {"HIGH_ERROR_RATE", "HIGH_LATENCY"}.issubset(
        {f.rule for f in results["auth-api"].findings}
    )

    # INC-102 local-llm-gateway: queue saturation (>80%), latency, error rate
    assert results["local-llm-gateway"].is_anomaly is True
    assert "QUEUE_SATURATION" in {f.rule for f in results["local-llm-gateway"].findings}
    assert results["local-llm-gateway"].max_queue_utilization_pct >= 90.0

    # INC-103 sso-gateway: error rate & latency
    assert results["sso-gateway"].is_anomaly is True
    assert {"HIGH_ERROR_RATE", "HIGH_LATENCY"}.issubset(
        {f.rule for f in results["sso-gateway"].findings}
    )

    # INC-104 report-worker: OOM restarts >= 2
    assert results["report-worker"].is_anomaly is True
    assert results["report-worker"].oom_restarts == 3
    assert "OOM_RESTART_LOOP" in {f.rule for f in results["report-worker"].findings}

    # INC-105 partner-api-gw: high 429 error rate, normal latency
    assert results["partner-api-gw"].is_anomaly is True
    assert {f.rule for f in results["partner-api-gw"].findings} == {"HIGH_ERROR_RATE"}

    # INC-106 checkout-api: normal 3x traffic spike MUST NOT trigger anomaly
    assert results["checkout-api"].is_anomaly is False
    assert results["checkout-api"].findings == []

    # INC-107 product-forecast & platform-backup
    assert results["product-forecast"].is_anomaly is True
    assert results["platform-backup"].is_anomaly is True


def test_runbook_corpus_and_dry_run_cli(seeded_conn: sqlite3.Connection) -> None:
    chunks = collect_runbook_chunks()
    doc_ids = {c.doc_id for c in chunks}
    required_docs = {
        "rb-auth-db-pool",
        "rb-llm-gateway-queue",
        "rb-sso-jwks-cache",
        "rb-worker-oom",
        "rb-partner-rate-limit",
        "rb-traffic-spike-triage",
        "platform-backup-restore-runbook",
        "cluster-rebuild-runbook",
        "tailnet-minio-runbook",
        "keycloak-operations",
        "product-tenant-onboarding-guide",
        "adr-0004-refit-12gb-free-tier",
        "adr-0005-iac-layering-repo-boundary",
        "adr-0007-tenant-onboarding-boundary",
        "adr-0009-isolated-experiment-plane",
        "adr-0010-telemetry-forecaster-promotion",
    }
    assert required_docs.issubset(doc_ids)

    row = seeded_conn.execute(
        "SELECT embedding_ollama_json, embedding_gemini_json FROM runbook_chunks LIMIT 1"
    ).fetchone()
    assert row is not None
    vec_o = json.loads(row[0])
    vec_g = json.loads(row[1])
    assert isinstance(vec_o, list) and len(vec_o) == 768
    assert isinstance(vec_g, list) and len(vec_g) == 768

    # Verify CLI --dry-run execution
    proc = subprocess.run(
        [sys.executable, "bake/build_seed_db.py", "--dry-run"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[DRY-RUN]" in proc.stdout
    assert '"incidents": 7' in proc.stdout


def test_config_and_stateless_copy_and_fastapi_skeleton(tmp_path: Path) -> None:
    assert resolve_ollama_model("gemma4") == "gemma4:12b"
    assert resolve_ollama_model("gemma4:26b") == "gemma4:26b"

    baked = tmp_path / "baked.sqlite"
    runtime = tmp_path / "runtime.sqlite"
    conn = sqlite3.connect(baked)
    load_seed_scenarios(conn)
    conn.close()

    copied = init_runtime_db(baked_path=baked, runtime_path=runtime, force=True)
    assert copied == runtime
    assert runtime.exists()

    # Mutate runtime DB and verify baked DB stays clean
    r_conn = sqlite3.connect(runtime)
    r_conn.execute("DELETE FROM incidents WHERE incident_id = 'INC-101'")
    r_conn.commit()
    r_conn.close()

    b_conn = sqlite3.connect(baked)
    baked_count = b_conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
    b_conn.close()
    assert baked_count == 7

    with TestClient(app) as client:
        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json()["status"] == "ok"

        mt = client.get("/metrics")
        assert mt.status_code == 200
        assert "aporiax_triage_up 1" in mt.text
        assert "aporiax_triage_incidents_total" in mt.text
