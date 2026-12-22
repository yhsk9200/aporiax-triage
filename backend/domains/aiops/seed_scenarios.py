"""7 core AI Ops & platform incident scenarios (INC-101 ~ INC-107) seed loader."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

# Fixed canonical reference timestamp for deterministic Drill Mode replay
SEED_REFERENCE_TIME = datetime(2026, 12, 23, 2, 30, 0, tzinfo=timezone.utc)


def _ts(minutes_ago: int) -> str:
    return (SEED_REFERENCE_TIME - timedelta(minutes=minutes_ago)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


SERVICES: list[tuple[str, str, str, str, float, float]] = [
    ("auth-api", "Auth Token Service", "tier-1", "identity-platform", 1.0, 400.0),
    ("local-llm-gateway", "Local LLM Gateway", "tier-1", "ai-serving", 1.5, 1800.0),
    ("sso-gateway", "Enterprise SSO Gateway", "tier-1", "identity-platform", 0.5, 500.0),
    ("report-worker", "Async Report Worker", "tier-2", "data-reporting", 1.0, 1500.0),
    ("partner-api-gw", "B2B Partner API Gateway", "tier-1", "partner-integrations", 1.0, 600.0),
    ("checkout-api", "Checkout Core API", "tier-1", "commerce-core", 0.5, 500.0),
    ("product-forecast", "Telemetry Forecaster (MLOps)", "tier-2", "platform-mlops", 1.0, 800.0),
    ("platform-backup", "Platform Backup Job (GitOps)", "tier-2", "platform-infra", 0.5, 1500.0),
]

INCIDENTS: list[tuple[str, str, str, str, str, str, int]] = [
    (
        "INC-101",
        "auth-api",
        "critical",
        "[INC-101] auth-api v2.4.1 배포 직후 DB 커넥션 풀 고갈 및 5xx 급증",
        "open",
        _ts(5),
        45,
    ),
    (
        "INC-102",
        "local-llm-gateway",
        "high",
        "[INC-102] local-llm-gateway 배치 요청 20건 유입으로 큐 포화율 95% 및 TTFT 지연",
        "open",
        _ts(4),
        40,
    ),
    (
        "INC-103",
        "sso-gateway",
        "critical",
        "[INC-103] sso-gateway Keycloak JWKS 캐시 만료 및 IdP 응답 지연 연쇄 타임아웃",
        "open",
        _ts(6),
        50,
    ),
    (
        "INC-104",
        "report-worker",
        "high",
        "[INC-104] report-worker 대용량 리포트 파싱 중 메모리 누수 및 OOM 재시작 루프",
        "open",
        _ts(3),
        45,
    ),
    (
        "INC-105",
        "partner-api-gw",
        "high",
        "[INC-105] partner-api-gw RATE_LIMIT_PER_MIN 오설정 배포로 429 대량 차단",
        "open",
        _ts(4),
        35,
    ),
    (
        "INC-106",
        "checkout-api",
        "info",
        "[INC-106] checkout-api 마케팅 트래픽 3배 스파이크 (에러율/지연 정상 - 오탐 검증)",
        "monitoring",
        _ts(2),
        45,
    ),
    (
        "INC-107",
        "product-forecast",
        "warning",
        "[INC-107] aporiax 플랫폼 ForecastModelDrift & PlatformBackupStale 동시 경보",
        "open",
        _ts(7),
        55,
    ),
]


def _build_metrics_rows() -> list[tuple[str, str, float, float, float, float, float, int]]:
    rows: list[tuple[str, str, float, float, float, float, float, int]] = []

    # INC-101: auth-api (healthy until 20m ago when v2.4.1 deployed, then DB pool exhaustion)
    auth_series = [
        (30, 118.0, 0.2, 165.0, 31.0, 44.0, 1),
        (25, 122.0, 0.2, 172.0, 33.0, 45.0, 1),
        (20, 124.0, 0.3, 185.0, 36.0, 46.0, 1),
        (15, 128.0, 4.5, 1240.0, 74.0, 49.0, 4),
        (10, 130.0, 11.2, 2480.0, 91.0, 52.0, 8),
        (5, 126.0, 16.8, 3150.0, 97.5, 54.0, 11),
        (2, 125.0, 18.4, 3420.0, 98.5, 55.0, 12),
    ]
    for mins, rps, err, p95, dbp, mem, qd in auth_series:
        rows.append(("auth-api", _ts(mins), rps, err, p95, dbp, mem, qd))

    # INC-102: local-llm-gateway (queue_depth spikes to 18-19 out of 20 = 90%-95%)
    llm_series = [
        (30, 6.0, 0.2, 680.0, 10.0, 52.0, 2),
        (25, 7.0, 0.2, 710.0, 10.0, 53.0, 2),
        (20, 8.0, 0.4, 790.0, 10.0, 55.0, 3),
        (15, 18.0, 1.8, 1920.0, 12.0, 64.0, 13),
        (10, 20.0, 3.4, 3380.0, 12.0, 71.0, 18),
        (5, 20.0, 4.8, 4650.0, 12.0, 74.0, 19),
        (2, 19.0, 4.5, 4490.0, 12.0, 73.0, 18),
    ]
    for mins, rps, err, p95, dbp, mem, qd in llm_series:
        rows.append(("local-llm-gateway", _ts(mins), rps, err, p95, dbp, mem, qd))

    # INC-103: sso-gateway (Keycloak JWKS cache expiry + IdP latency cascade)
    sso_series = [
        (30, 84.0, 0.1, 140.0, 20.0, 41.0, 1),
        (25, 86.0, 0.1, 148.0, 21.0, 41.0, 1),
        (20, 88.0, 0.8, 420.0, 22.0, 42.0, 2),
        (15, 92.0, 6.2, 2310.0, 26.0, 44.0, 5),
        (10, 90.0, 10.4, 3410.0, 29.0, 46.0, 7),
        (5, 89.0, 12.6, 3890.0, 31.0, 47.0, 8),
        (2, 87.0, 11.9, 3720.0, 30.0, 47.0, 7),
    ]
    for mins, rps, err, p95, dbp, mem, qd in sso_series:
        rows.append(("sso-gateway", _ts(mins), rps, err, p95, dbp, mem, qd))

    # INC-104: report-worker (memory leak climb to 97.4% -> OOMKilled restarts)
    worker_series = [
        (30, 14.0, 0.3, 620.0, 18.0, 56.0, 2),
        (25, 15.0, 0.4, 690.0, 19.0, 68.0, 2),
        (20, 16.0, 1.2, 980.0, 20.0, 81.5, 4),
        (15, 15.0, 2.9, 1740.0, 22.0, 92.0, 6),
        (10, 13.0, 4.6, 2380.0, 22.0, 96.8, 8),
        (5, 12.0, 5.2, 2640.0, 21.0, 97.4, 9),
        (2, 11.0, 4.9, 2510.0, 21.0, 94.2, 8),
    ]
    for mins, rps, err, p95, dbp, mem, qd in worker_series:
        rows.append(("report-worker", _ts(mins), rps, err, p95, dbp, mem, qd))

    # INC-105: partner-api-gw (429 error rate spikes to 41.2%, latency stays low ~185ms)
    partner_series = [
        (30, 240.0, 0.2, 170.0, 22.0, 36.0, 1),
        (25, 245.0, 0.2, 175.0, 22.0, 36.0, 1),
        (20, 238.0, 0.3, 172.0, 22.0, 37.0, 1),
        (15, 242.0, 38.6, 182.0, 22.0, 37.0, 1),
        (10, 250.0, 41.2, 185.0, 22.0, 38.0, 1),
        (5, 246.0, 40.5, 180.0, 22.0, 38.0, 1),
        (2, 244.0, 39.8, 178.0, 22.0, 38.0, 1),
    ]
    for mins, rps, err, p95, dbp, mem, qd in partner_series:
        rows.append(("partner-api-gw", _ts(mins), rps, err, p95, dbp, mem, qd))

    # INC-106: checkout-api (healthy 3x RPS spike: 145 -> 440, error_rate <= 0.14%, p95 <= 320ms)
    checkout_series = [
        (30, 145.0, 0.09, 235.0, 32.0, 46.0, 1),
        (25, 152.0, 0.10, 242.0, 34.0, 47.0, 1),
        (20, 260.0, 0.11, 275.0, 40.0, 50.0, 2),
        (15, 385.0, 0.12, 298.0, 45.0, 52.0, 2),
        (10, 440.0, 0.14, 320.0, 48.0, 54.0, 3),
        (5, 428.0, 0.11, 310.0, 47.0, 53.0, 2),
        (2, 415.0, 0.10, 302.0, 46.0, 53.0, 2),
    ]
    for mins, rps, err, p95, dbp, mem, qd in checkout_series:
        rows.append(("checkout-api", _ts(mins), rps, err, p95, dbp, mem, qd))

    # INC-107: product-forecast & platform-backup
    forecast_series = [
        (30, 4.0, 0.0, 190.0, 0.0, 58.0, 1),
        (20, 4.0, 1.5, 230.0, 0.0, 60.0, 1),
        (10, 4.0, 4.2, 410.0, 0.0, 62.0, 1),
        (5, 4.0, 4.8, 440.0, 0.0, 62.0, 1),
        (2, 4.0, 4.5, 420.0, 0.0, 61.0, 1),
    ]
    for mins, rps, err, p95, dbp, mem, qd in forecast_series:
        rows.append(("product-forecast", _ts(mins), rps, err, p95, dbp, mem, qd))

    backup_series = [
        (30, 0.2, 0.0, 420.0, 12.0, 28.0, 0),
        (15, 0.2, 50.0, 2400.0, 12.0, 30.0, 1),
        (5, 0.2, 100.0, 3100.0, 12.0, 31.0, 1),
    ]
    for mins, rps, err, p95, dbp, mem, qd in backup_series:
        rows.append(("platform-backup", _ts(mins), rps, err, p95, dbp, mem, qd))

    return rows


DEPLOYMENTS: list[tuple[str, str, str, str, str, str, str, str]] = [
    (
        "DEP-2026-101",
        "auth-api",
        "v2.4.1",
        "v2.4.0",
        _ts(22),
        "backend-bot",
        "Batch token verification query refactor & pool timeout tuning",
        "- query: SELECT id, status FROM tokens WHERE token_hash = $1\n"
        "+ query: SELECT * FROM tokens JOIN user_sessions ON ... FOR UPDATE\n"
        "- DB_POOL_ACQUIRE_TIMEOUT_MS=2500\n"
        "+ DB_POOL_ACQUIRE_TIMEOUT_MS=500\n"
        "+ BATCH_VERIFY_HOLD_CONNECTION=true",
    ),
    (
        "DEP-2026-102",
        "local-llm-gateway",
        "v1.8.1",
        "v1.8.0",
        _ts(35),
        "ml-serving-ci",
        "Increase max context window for batch summarization requests",
        "- BATCH_MAX_CONTEXT_TOKENS=4096\n"
        "+ BATCH_MAX_CONTEXT_TOKENS=16384\n"
        "  MAX_CONCURRENT_SLOTS=3",
    ),
    (
        "DEP-2026-103",
        "sso-gateway",
        "v1.5.2",
        "v1.5.1",
        _ts(1200),
        "iam-ops",
        "Routine OIDC client metadata sync for Grafana SSO",
        "  OIDC_ISSUER=https://aporiax-auth.duckdns.org/realms/aporiax\n"
        "  JWKS_CACHE_TTL_SEC=300\n"
        "  JWKS_STALE_WHILE_REVALIDATE=false",
    ),
    (
        "DEP-2026-104",
        "report-worker",
        "v3.2.0",
        "v3.1.2",
        _ts(40),
        "reporting-dev",
        "Enable high-resolution full-document export buffer",
        "- REPORT_STREAM_CHUNKS=true\n"
        "+ REPORT_STREAM_CHUNKS=false\n"
        "+ EXPORT_IN_MEMORY_BUFFER=true",
    ),
    (
        "DEP-2026-105",
        "partner-api-gw",
        "v1.12.4",
        "v1.12.3",
        _ts(18),
        "platform-release",
        "Update B2B partner gateway rate-limit threshold config",
        "- RATE_LIMIT_PER_MIN=600\n"
        "+ RATE_LIMIT_PER_MIN=60\n"
        "  RATE_LIMIT_BURST=10",
    ),
    (
        "DEP-2026-106",
        "checkout-api",
        "v4.9.0",
        "v4.8.9",
        _ts(4320),
        "commerce-release",
        "Scheduled seasonal tax table update (72h ago, no recent changes)",
        "  TAX_TABLE_VERSION=2026Q4\n"
        "  HPA_MAX_REPLICAS=8",
    ),
    (
        "DEP-2026-107",
        "product-forecast",
        "sha-e7b2019f4410",
        "sha-9c4f12ab301e",
        _ts(45),
        "github-actions[bot]",
        "Image baking promotion PR: telemetry-forecaster champion v4 (ADR-0010)",
        "- image: ghcr.io/yhsk9200/aporiax-forecast:sha-9c4f12ab301e\n"
        "+ image: ghcr.io/yhsk9200/aporiax-forecast:sha-e7b2019f4410\n"
        "+ MLFLOW_MODEL_ALIAS=champion (version=4)",
    ),
    (
        "DEP-2026-107-B",
        "platform-backup",
        "v1.2.0",
        "v1.1.9",
        _ts(2880),
        "platform-admin",
        "Backup script checksum & pg_restore verification update",
        "  BACKUP_DBS=(keycloak_db mlflow_db)\n"
        "  NAS_MINIO_ENDPOINT=http://100.69.142.125:9000",
    ),
]


ERROR_LOGS: list[tuple[str, str, str, str, str, str, str]] = [
    # INC-101 auth-api
    (
        "LOG-101-1",
        "auth-api",
        _ts(6),
        "ERROR",
        "ERR_DB_POOL_EXHAUSTED",
        "psycopg_pool.PoolTimeout: couldn't get a connection after 500ms (active=50/50)",
        "auth_api/tokens.py:142 in batch_verify_tokens -> pool.connection(timeout=0.5)",
    ),
    (
        "LOG-101-2",
        "auth-api",
        _ts(4),
        "ERROR",
        "ERR_DB_POOL_EXHAUSTED",
        "HTTP 503 Service Unavailable during /v1/auth/verify-batch",
        "uvicorn/middleware -> auth_api.routes.verify_batch -> PoolTimeout",
    ),
    (
        "LOG-101-3",
        "auth-api",
        _ts(2),
        "ERROR",
        "ERR_TOKEN_VERIFY_500",
        "Token verification failed due to exhausted PostgreSQL connection pool",
        "auth_api/db.py:88 -> ConnectionPool(max_size=50, waiting=43)",
    ),
    # INC-102 local-llm-gateway
    (
        "LOG-102-1",
        "local-llm-gateway",
        _ts(5),
        "ERROR",
        "ERR_LLM_QUEUE_SATURATED",
        "In-memory request queue utilization reached 95.0% (19/20); TTFT degraded to 4650ms",
        "gateway/queue_gateway.py -> asyncio.Semaphore(3) wait_queue=19",
    ),
    (
        "LOG-102-2",
        "local-llm-gateway",
        _ts(3),
        "ERROR",
        "ERR_QUEUE_WAIT_TIMEOUT",
        "Request exceeded QUEUE_TIMEOUT_MS=3000 while waiting for Mac Metal gemma4 slot",
        "gateway/queue_gateway.py -> asyncio.wait_for(acquire, timeout=3.0)",
    ),
    # INC-103 sso-gateway
    (
        "LOG-103-1",
        "sso-gateway",
        _ts(7),
        "ERROR",
        "ERR_JWKS_CACHE_EXPIRED",
        "JWKS key cache expired and synchronous refresh from Keycloak IdP timed out",
        "GET https://aporiax-auth.duckdns.org/realms/aporiax/protocol/openid-connect/certs -> ReadTimeout(3.0s)",
    ),
    (
        "LOG-103-2",
        "sso-gateway",
        _ts(4),
        "ERROR",
        "ERR_IDP_UPSTREAM_TIMEOUT",
        "Upstream Keycloak pod platform-iam-keycloak responding slowly (>3500ms)",
        "sso_gateway/oidc.py:210 -> verify_jwt_signature -> JWKSFetchError",
    ),
    # INC-104 report-worker (3 OOMKilled events -> triggers oom_restarts >= 2)
    (
        "LOG-104-1",
        "report-worker",
        _ts(14),
        "CRITICAL",
        "ERR_OOM_KILLED",
        "Container report-worker terminated with exit_code=137 reason=OOMKilled",
        "report_worker/parser.py:94 -> pdf_bytes = file.read() (allocated 518Mi / limit 512Mi)",
    ),
    (
        "LOG-104-2",
        "report-worker",
        _ts(9),
        "CRITICAL",
        "ERR_OOM_KILLED",
        "Container report-worker OOMKilled restart #2 during large CSV/PDF batch export",
        "kubelet pod/report-worker-7c8f9 -> LastState: Terminated(OOMKilled, ExitCode 137)",
    ),
    (
        "LOG-104-3",
        "report-worker",
        _ts(3),
        "CRITICAL",
        "ERR_OOM_KILLED",
        "Container report-worker OOMKilled restart #3 (CrashLoopBackOff risk)",
        "report_worker/exporter.py:118 -> MemoryError / cgroup memory.oom_control",
    ),
    # INC-105 partner-api-gw
    (
        "LOG-105-1",
        "partner-api-gw",
        _ts(8),
        "WARN",
        "ERR_RATE_LIMIT_429",
        "HTTP 429 Too Many Requests for partner_id=acme-b2b (limit=60/min, observed=245/min)",
        "partner_gw/limiter.py:55 -> TokenBucket(rate_per_min=60) rejected request",
    ),
    (
        "LOG-105-2",
        "partner-api-gw",
        _ts(3),
        "ERROR",
        "ERR_RATE_LIMIT_429",
        "41.2% of B2B partner API traffic rejected with HTTP 429 after v1.12.4 config rollout",
        "partner_gw/middleware.py:31 -> rate_limit_exceeded partner_tier=enterprise",
    ),
    # INC-106 checkout-api deliberately has ZERO error logs (healthy 3x RPS spike)
    # INC-107 product-forecast & platform-backup
    (
        "LOG-107-1",
        "product-forecast",
        _ts(8),
        "WARN",
        "ERR_FORECAST_MODEL_DRIFT",
        "Alert ForecastModelDrift firing: 1h MAE 142.4MB > 100MB and 1.82x persistence baseline (78.1MB)",
        "forecast-rules.yaml -> avg_over_time(forecast:abs_error_mb[1h])=142.4 vs 1.5*78.1=117.15",
    ),
    (
        "LOG-107-2",
        "platform-backup",
        _ts(6),
        "ERROR",
        "ERR_PLATFORM_BACKUP_STALE",
        "Alert PlatformBackupStale firing: 36h since last verified NAS backup; tailnet MinIO 100.69.142.125:9000 unreachable",
        "scripts/platform-backup.sh -> mc ls nas/platform-backups -> dial tcp 100.69.142.125:9000: i/o timeout",
    ),
]


def apply_schema(conn: sqlite3.Connection) -> None:
    """Execute DDL from schema.sql."""
    ddl = SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(ddl)


def load_seed_scenarios(conn: sqlite3.Connection) -> dict[str, int]:
    """Populate services, incidents, metrics_timeseries, deployments, and error_logs."""
    apply_schema(conn)

    metrics_rows = _build_metrics_rows()

    with conn:
        conn.execute("DELETE FROM action_tickets")
        conn.execute("DELETE FROM gateway_request_logs")
        conn.execute("DELETE FROM error_logs")
        conn.execute("DELETE FROM deployments")
        conn.execute("DELETE FROM metrics_timeseries")
        conn.execute("DELETE FROM incidents")
        conn.execute("DELETE FROM services")

        conn.executemany(
            """
            INSERT INTO services (service_id, name, tier, owner_team, slo_error_rate, slo_p95_ms)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            SERVICES,
        )
        conn.executemany(
            """
            INSERT INTO incidents (
                incident_id, service_id, severity, title, status, detected_at, mttr_baseline_min
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            INCIDENTS,
        )
        conn.executemany(
            """
            INSERT INTO metrics_timeseries (
                service_id, timestamp, rps, error_rate_pct, p95_latency_ms,
                db_pool_usage_pct, memory_usage_pct, queue_depth
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            metrics_rows,
        )
        conn.executemany(
            """
            INSERT INTO deployments (
                deploy_id, service_id, version, previous_version, deployed_at,
                author, change_summary, config_diff
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            DEPLOYMENTS,
        )
        conn.executemany(
            """
            INSERT INTO error_logs (
                log_id, service_id, timestamp, level, error_code, message, trace_sample
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ERROR_LOGS,
        )

    return {
        "services": len(SERVICES),
        "incidents": len(INCIDENTS),
        "metrics_timeseries": len(metrics_rows),
        "deployments": len(DEPLOYMENTS),
        "error_logs": len(ERROR_LOGS),
    }
