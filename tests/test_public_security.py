"""Tests for public-exposure security hardening (rate limits, guards, masking, 404)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from backend.config import get_settings, init_runtime_db
from backend.core.gateway.base import (
    GatewayError,
    GatewayMetrics,
    GatewayRequest,
    GatewayResponse,
    ModelProvider,
    ProviderExecutionError,
    ProviderUnavailableError,
    QueueFullError,
)
from backend.core.gateway.queue_gateway import ConcurrencyQueueGateway
from backend.core.gateway.rate_limiter import TriageRateLimiter, extract_client_ip
from backend.main import app


class _CountingTriageProvider(ModelProvider):
    """Minimal mock provider counting generate() invocations."""

    def __init__(self) -> None:
        self.calls = 0

    @property
    def name(self) -> str:
        return "ollama"

    @property
    def default_model(self) -> str:
        return "gemma4:12b"

    async def health_check(self, timeout_sec: float = 1.5) -> bool:
        return True

    async def generate(self, request: GatewayRequest) -> GatewayResponse:
        self.calls += 1
        return GatewayResponse(
            content="Mock triage complete.",
            tool_calls=[],
            provider=self.name,
            model=self.default_model,
            metrics=GatewayMetrics(
                request_id=request.request_id,
                provider=self.name,
                model=self.default_model,
                ttft_ms=5.0,
                total_latency_ms=10.0,
                tokens_per_sec=100.0,
                tool_calls_count=0,
                status="OK",
            ),
        )


def _make_request(
    headers: list[tuple[bytes, bytes]] | None = None,
    client: tuple[str, int] | None = ("10.0.0.5", 12345),
) -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/agent/triage",
        "headers": headers or [],
        "client": client,
    }
    return Request(scope)


@pytest.fixture()
def isolated_security_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    runtime_db = tmp_path / "triage_runtime.sqlite"
    monkeypatch.setenv("RUNTIME_DB_PATH", str(runtime_db))
    monkeypatch.delenv("ALLOW_LIVE_LOAD_TEST", raising=False)
    monkeypatch.delenv("ALLOW_REMOTE_EVAL_RUN", raising=False)
    monkeypatch.delenv("EXPOSE_INTERNAL_ENDPOINTS", raising=False)
    monkeypatch.delenv("TRIAGE_RATE_LIMIT_PER_IP_PER_MIN", raising=False)
    monkeypatch.delenv("TRIAGE_RATE_LIMIT_GLOBAL_PER_DAY", raising=False)
    get_settings.cache_clear()
    settings = get_settings()
    init_runtime_db(baked_path=settings.baked_db_path, runtime_path=runtime_db, force=True)

    prev_limiter = getattr(app.state, "triage_rate_limiter", None)
    prev_gateway = getattr(app.state, "gateway", None)
    app.state.triage_rate_limiter = None
    try:
        yield runtime_db
    finally:
        app.state.triage_rate_limiter = prev_limiter
        app.state.gateway = prev_gateway
        get_settings.cache_clear()


def test_triage_rate_limiter_per_ip_and_global_daily_caps() -> None:
    now = [1000.0]
    limiter = TriageRateLimiter(
        per_ip_per_minute=6,
        global_per_day=10,
        clock=lambda: now[0],
    )

    for _ in range(6):
        allowed, retry_after, detail = limiter.check_and_record("198.51.100.1")
        assert allowed is True
        assert retry_after == 0
        assert detail == ""

    allowed, retry_after, detail = limiter.check_and_record("198.51.100.1")
    assert allowed is False
    assert retry_after == 61
    assert "공개 데모 IP당 분당 6회 제한" in detail

    # Advance 60s -> per-IP window expires, 4 more allowed until global cap of 10
    now[0] = 1060.0
    for _ in range(4):
        allowed, _, _ = limiter.check_and_record("198.51.100.1")
        assert allowed is True

    # Different IP is still blocked by global daily cap (10/10)
    allowed, retry_after, detail = limiter.check_and_record("198.51.100.2")
    assert allowed is False
    assert retry_after >= 1
    assert "일일 AI 분석 한도" in detail

    # Advance past 86400s from first timestamp -> global window expires
    now[0] = 87400.0
    allowed, retry_after, detail = limiter.check_and_record("198.51.100.2")
    assert allowed is True
    assert retry_after == 0
    assert detail == ""


def test_extract_client_ip_precedence() -> None:
    req_cf = _make_request(
        headers=[
            (b"cf-connecting-ip", b" 203.0.113.9 "),
            (b"x-forwarded-for", b"198.51.100.2, 10.0.0.1"),
        ],
        client=("127.0.0.1", 8080),
    )
    assert extract_client_ip(req_cf) == "203.0.113.9"

    req_xff = _make_request(
        headers=[(b"x-forwarded-for", b"198.51.100.2, 10.0.0.1")],
        client=("127.0.0.1", 8080),
    )
    assert extract_client_ip(req_xff) == "198.51.100.2"

    req_direct = _make_request(client=("192.0.2.44", 8080))
    assert extract_client_ip(req_direct) == "192.0.2.44"

    req_unknown = _make_request(client=None)
    assert extract_client_ip(req_unknown) == "unknown"


def test_triage_endpoint_enforces_rate_limit_with_retry_after(
    isolated_security_env: Path,
) -> None:
    provider = _CountingTriageProvider()
    with TestClient(app) as client:
        app.state.gateway = ConcurrencyQueueGateway(
            primary=provider,
            fallback=None,
            max_concurrent=3,
            max_queue_size=12,
            queue_timeout_ms=3000,
            db_path=isolated_security_env,
        )

        for idx in range(6):
            resp = client.post(
                "/api/agent/triage",
                headers={"CF-Connecting-IP": "203.0.113.50"},
                json={"message": f"Check INC-101 #{idx}", "mode": "drill"},
            )
            assert resp.status_code == 200

        blocked = client.post(
            "/api/agent/triage",
            headers={"CF-Connecting-IP": "203.0.113.50"},
            json={"message": "Check INC-101 #7", "mode": "drill"},
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1
        assert "공개 데모 IP당 분당 6회 제한" in blocked.json()["detail"]
        assert provider.calls == 6

        # Different client IP still succeeds
        other_ip = client.post(
            "/api/agent/triage",
            headers={"CF-Connecting-IP": "203.0.113.51"},
            json={"message": "Check INC-101 other IP", "mode": "drill"},
        )
        assert other_ip.status_code == 200
        assert provider.calls == 7


def test_gateway_load_test_blocks_live_by_default_allows_simulate(
    isolated_security_env: Path,
) -> None:
    with TestClient(app) as client:
        live_resp = client.post(
            "/api/gateway/load-test",
            json={"concurrency": 3, "mode": "live"},
        )
        assert live_resp.status_code == 403
        assert "live 부하 테스트" in live_resp.json()["detail"]

        sim_resp = client.post(
            "/api/gateway/load-test",
            json={"concurrency": 3, "mode": "simulate"},
        )
        assert sim_resp.status_code == 200
        assert sim_resp.json()["mode"] == "simulate"
        assert sim_resp.json()["summary"]["total"] == 3


def test_eval_run_blocked_by_default(isolated_security_env: Path) -> None:
    with TestClient(app) as client:
        resp = client.post(
            "/api/eval/run",
            json={"mode": "mock", "write_report": False},
        )
        assert resp.status_code == 403
        assert "원격 Eval 실행" in resp.json()["detail"]


def test_cluster_status_masks_internal_endpoints_by_default(
    isolated_security_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with TestClient(app) as client:
        resp = client.get("/api/cluster/status")
        assert resp.status_code == 200
        data = resp.json()
        assert set(data["components"].keys()) == {"prometheus", "alertmanager", "argocd"}
        for name, comp in data["components"].items():
            assert comp["endpoint"] == "in-cluster (masked)"
            assert comp["component"] == name
            assert "available" in comp
            assert "status" in comp
            assert "checked_at" in comp

        monkeypatch.setenv("EXPOSE_INTERNAL_ENDPOINTS", "true")
        get_settings.cache_clear()
        exposed_resp = client.get("/api/cluster/status")
        assert exposed_resp.status_code == 200
        exposed = exposed_resp.json()
        for comp in exposed["components"].values():
            assert comp["endpoint"] != "in-cluster (masked)"


def test_spa_fallback_long_scanner_payload_returns_404(
    isolated_security_env: Path,
) -> None:
    with TestClient(app) as client:
        scanner_path = "/app/@id/" + ("a" * 400)
        resp = client.get(scanner_path)
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Not Found"

        over_limit = client.get("/" + ("x" * 257))
        assert over_limit.status_code == 404

        null_byte = client.get("/foo%00bar")
        assert null_byte.status_code == 404


class _ErrorRaisingProvider(ModelProvider):
    """Mock provider that raises a configurable GatewayError."""

    def __init__(self) -> None:
        self.exc: GatewayError | None = None

    @property
    def name(self) -> str:
        return "ollama"

    @property
    def default_model(self) -> str:
        return "gemma4:12b"

    async def health_check(self, timeout_sec: float = 1.5) -> bool:
        return True

    async def generate(self, request: GatewayRequest) -> GatewayResponse:
        assert self.exc is not None
        raise self.exc


def test_triage_gateway_errors_return_structured_korean_http_responses(
    isolated_security_env: Path,
) -> None:
    provider = _ErrorRaisingProvider()
    cases: list[tuple[GatewayError, int, str]] = [
        (
            ProviderExecutionError("Gemini returned HTTP 503: overload", upstream_status=503),
            503,
            "혼잡",
        ),
        (
            ProviderExecutionError("Gemini returned HTTP 429: quota", upstream_status=429),
            429,
            "호출 한도",
        ),
        (
            ProviderExecutionError("Gemini request timed out after 45s", upstream_status=504),
            504,
            "시간이 초과",
        ),
        (
            ProviderExecutionError("Gemini returned HTTP 401: invalid key", upstream_status=401),
            503,
            "인증",
        ),
        (
            ProviderExecutionError("Gemini returned HTTP 400: invalid schema", upstream_status=400),
            502,
            "형식",
        ),
        (
            QueueFullError("Gateway queue is full"),
            429,
            "대기열",
        ),
        (
            ProviderUnavailableError("GEMINI_API_KEY is not configured"),
            503,
            "사용할 수 없는 상태",
        ),
    ]

    with TestClient(app) as client:
        app.state.gateway = ConcurrencyQueueGateway(
            primary=provider,
            fallback=None,
            max_concurrent=3,
            max_queue_size=12,
            queue_timeout_ms=3000,
            db_path=isolated_security_env,
        )

        for idx, (exc, expected_status, expected_snippet) in enumerate(cases):
            provider.exc = exc
            resp = client.post(
                "/api/agent/triage",
                headers={"CF-Connecting-IP": f"203.0.113.{100 + idx}"},
                json={"message": "Check INC-101 root cause", "mode": "drill"},
            )
            assert resp.status_code == expected_status
            detail = resp.json()["detail"]
            assert expected_snippet in detail
            assert "Traceback" not in detail
            assert "GEMINI_API_KEY is not configured" not in detail
