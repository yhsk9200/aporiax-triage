"""Integration tests for Session 4: FastAPI SPA serving and 3-panel console API contracts."""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.config import get_settings, init_runtime_db
from backend.core.gateway.base import (
    GatewayMetrics,
    GatewayRequest,
    GatewayResponse,
    ModelProvider,
    ToolCall,
)
from backend.core.gateway.queue_gateway import ConcurrencyQueueGateway
from backend.domains.aiops.live_clients import LiveClusterClients, UNAVAILABLE_STATUS
from backend.main import app, mount_spa_frontend


class _MockTriageProvider(ModelProvider):
    """Scripted provider simulating tool calls and final triage answer."""

    def __init__(self, steps: list[tuple[str, list[ToolCall]]]) -> None:
        self._steps = list(steps)
        self.requests: list[GatewayRequest] = []

    @property
    def name(self) -> str:
        return "ollama"

    @property
    def default_model(self) -> str:
        return "gemma4:12b"

    async def health_check(self, timeout_sec: float = 1.5) -> bool:
        return True

    async def generate(self, request: GatewayRequest) -> GatewayResponse:
        self.requests.append(request)
        content, tool_calls = (
            self._steps.pop(0) if self._steps else ("Triage summary complete.", [])
        )
        return GatewayResponse(
            content=content,
            tool_calls=tool_calls,
            provider=self.name,
            model=self.default_model,
            metrics=GatewayMetrics(
                request_id=request.request_id,
                provider=self.name,
                model=self.default_model,
                ttft_ms=12.5,
                total_latency_ms=34.0,
                tokens_per_sec=64.0,
                tool_calls_count=len(tool_calls),
                status="OK",
            ),
        )


@pytest.fixture()
def isolated_runtime_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    runtime_db = tmp_path / "triage_runtime.sqlite"
    monkeypatch.setenv("RUNTIME_DB_PATH", str(runtime_db))
    get_settings.cache_clear()
    settings = get_settings()
    init_runtime_db(
        baked_path=settings.baked_db_path,
        runtime_path=runtime_db,
        force=True,
    )
    yield runtime_db
    get_settings.cache_clear()


def test_spa_dist_assets_and_fallback_served(isolated_runtime_db: Path) -> None:
    dist_index = Path(__file__).resolve().parent.parent / "frontend" / "dist" / "index.html"
    assert dist_index.is_file(), "Run 'cd frontend && npm run build' before running SPA tests."

    with TestClient(app) as client:
        res = client.get("/")
        assert res.status_code == 200
        assert "text/html" in res.headers["content-type"]
        assert '<div id="root"></div>' in res.text
        assert "aporiax-triage" in res.text

        # Verify built JS/CSS asset referenced in index.html is served under /assets
        asset_matches = re.findall(r'/(assets/[^"\']+)', res.text)
        assert asset_matches, "Expected Vite asset links in built index.html"
        for asset_path in asset_matches:
            asset_resp = client.get(f"/{asset_path}")
            assert asset_resp.status_code == 200

        # Static file in dist root (favicon)
        fav = client.get("/favicon.svg")
        assert fav.status_code == 200

        # Client-side SPA route fallback returns index.html
        spa_route = client.get("/incidents/INC-101")
        assert spa_route.status_code == 200
        assert '<div id="root"></div>' in spa_route.text

        # Unknown API route must still return 404 JSON, never index.html
        unknown_api = client.get("/api/does-not-exist")
        assert unknown_api.status_code == 404
        assert unknown_api.json()["detail"] == "Not Found"

        # Path traversal attempt must not escape dist
        traversal = client.get("/../SPEC.md")
        assert traversal.status_code in (200, 404)
        if traversal.status_code == 200:
            assert '<div id="root"></div>' in traversal.text


def test_mount_spa_frontend_handles_missing_dist(tmp_path: Path) -> None:
    bare_app = FastAPI()
    mounted = mount_spa_frontend(bare_app, dist_dir=tmp_path / "missing-dist")
    assert mounted is False


def test_console_api_contracts_end_to_end(isolated_runtime_db: Path) -> None:
    with TestClient(app) as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["runtime_db_ready"] is True

        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        assert "aporiax_triage_incidents_total 7" in metrics.text

        # Cluster status graceful degradation outside K3s
        cluster = client.get("/api/cluster/status")
        assert cluster.status_code == 200
        cluster_json = cluster.json()
        assert cluster_json["badge"] == UNAVAILABLE_STATUS
        assert set(cluster_json["components"].keys()) == {
            "prometheus",
            "alertmanager",
            "argocd",
        }

        # Drill mode incidents list
        inc_list = client.get("/api/incidents?mode=drill")
        assert inc_list.status_code == 200
        list_json = inc_list.json()
        assert list_json["count"] == 7
        assert list_json["mttr_summary"]["target_min"] == 3
        ids = [item["incident_id"] for item in list_json["incidents"]]
        assert ids == [f"INC-{n}" for n in range(101, 108)]

        # Live mode includes graceful degradation cluster_status & live_alerts
        live_list = client.get("/api/incidents?mode=live")
        assert live_list.status_code == 200
        live_json = live_list.json()
        assert live_json["mode"] == "live"
        assert live_json["cluster_status"]["badge"] == UNAVAILABLE_STATUS
        assert live_json["live_alerts"]["status"] == UNAVAILABLE_STATUS

        # Incident detail for INC-107 includes related_services (platform-backup)
        detail = client.get("/api/incidents/INC-107?mode=drill")
        assert detail.status_code == 200
        detail_json = detail.json()
        assert detail_json["incident"]["incident_id"] == "INC-107"
        assert [s["service_id"] for s in detail_json["related_services"]] == ["platform-backup"]

        # Gateway status & 15-concurrency load test contract
        gw_status = client.get("/api/gateway/status")
        assert gw_status.status_code == 200
        assert gw_status.json()["max_concurrent"] >= 1

        load_test = client.post(
            "/api/gateway/load-test",
            json={"concurrency": 15, "mode": "simulate"},
        )
        assert load_test.status_code == 200
        lt_json = load_test.json()
        assert lt_json["concurrency"] == 15
        assert len(lt_json["results"]) == 15
        assert lt_json["summary"]["total"] == 15

        gw_logs = client.get("/api/gateway/logs?limit=25")
        assert gw_logs.status_code == 200
        assert gw_logs.json()["count"] >= 1

        # Scripted Agent Triage + HITL Ticket Approve flow
        mock_provider = _MockTriageProvider(
            steps=[
                (
                    "",
                    [
                        ToolCall(
                            id="tc-1",
                            name="get_recent_deployments",
                            arguments={"service_id": "auth-api", "lookback_hours": 6},
                        ),
                        ToolCall(
                            id="tc-2",
                            name="propose_incident_action",
                            arguments={
                                "incident_id": "INC-101",
                                "action_type": "ROLLBACK_REQUEST",
                                "summary": "Rollback auth-api v2.4.1 to v2.4.0 due to DB pool exhaustion.",
                                "cited_ids": ["DEP-2026-101"],
                            },
                        ),
                    ],
                ),
                (
                    "Root cause confirmed: DEP-2026-101 caused DB pool exhaustion. Created rollback ticket.",
                    [],
                ),
            ]
        )
        app.state.gateway = ConcurrencyQueueGateway(
            primary=mock_provider,
            fallback=None,
            max_concurrent=3,
            max_queue_size=12,
            queue_timeout_ms=3000,
            db_path=isolated_runtime_db,
        )

        triage = client.post(
            "/api/agent/triage",
            json={
                "incident_id": "INC-101",
                "message": "Analyze INC-101 root cause and propose action.",
                "mode": "drill",
            },
        )
        assert triage.status_code == 200
        tr_json = triage.json()
        assert tr_json["incident_id"] == "INC-101"
        assert len(tr_json["tool_traces"]) == 2
        assert "DEP-2026-101" in tr_json["citations"]
        assert tr_json["action_ticket"] is not None
        ticket_id = tr_json["action_ticket"]["ticket_id"]
        assert tr_json["action_ticket"]["status"] == "PENDING_APPROVAL"

        approve = client.post(
            f"/api/tickets/{ticket_id}/approve",
            json={"reviewer_note": "Approved via console test"},
        )
        assert approve.status_code == 200
        assert approve.json()["status"] == "APPROVED"
        assert approve.json()["reviewer_note"] == "Approved via console test"


def test_live_alerts_endpoint_and_live_alert_triage_context(isolated_runtime_db: Path) -> None:
    def live_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/api/v2/alerts" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "fingerprint": "wd-1",
                        "startsAt": "2026-12-30T00:00:00Z",
                        "status": {"state": "active"},
                        "labels": {"alertname": "Watchdog", "severity": "none"},
                        "annotations": {"summary": "Watchdog heartbeat"},
                    },
                    {
                        "fingerprint": "ii-2",
                        "startsAt": "2026-12-30T00:00:00Z",
                        "status": {"state": "active"},
                        "labels": {"alertname": "InfoInhibitor", "severity": "none"},
                        "annotations": {"summary": "Info inhibitor"},
                    },
                    {
                        "fingerprint": "cpu-3",
                        "startsAt": "2026-12-30T08:00:00Z",
                        "status": {"state": "active"},
                        "labels": {
                            "alertname": "CPUThrottlingHigh",
                            "namespace": "product-triage",
                            "pod": "aporiax-triage-xyz",
                            "container": "aporiax-triage",
                            "severity": "warning",
                        },
                        "annotations": {
                            "summary": "CPU throttling above 25%",
                            "description": "Container throttled",
                        },
                    },
                ],
            )
        if url.endswith("/-/ready") or url.endswith("/healthz"):
            return httpx.Response(200, text="ok")
        return httpx.Response(404)

    mock_provider = _MockTriageProvider(
        steps=[
            ("CPU throttling diagnosed using read-only cluster telemetry.", []),
        ]
    )

    with TestClient(app) as client:
        prev_live_clients = getattr(app.state, "live_clients", None)
        prev_gateway = getattr(app.state, "gateway", None)
        prev_limiter = getattr(app.state, "triage_rate_limiter", None)
        try:
            app.state.live_clients = LiveClusterClients(
                prometheus_url="http://prom.cluster.local:9090",
                alertmanager_url="http://am.cluster.local:9093",
                argocd_url="https://argocd.cluster.local",
                timeout_sec=0.5,
                transport=httpx.MockTransport(live_handler),
            )
            app.state.gateway = ConcurrencyQueueGateway(
                primary=mock_provider,
                fallback=None,
                max_concurrent=3,
                max_queue_size=12,
                queue_timeout_ms=3000,
                db_path=isolated_runtime_db,
            )
            app.state.triage_rate_limiter = None

            alerts_resp = client.get("/api/live/alerts?limit=20")
            assert alerts_resp.status_code == 200
            alerts_json = alerts_resp.json()
            assert alerts_json["status"] == "OK"
            assert alerts_json["watchdog_ok"] is True
            assert alerts_json["suppressed_meta_count"] == 2
            assert alerts_json["count"] == 1
            assert alerts_json["logs"][0]["alertname"] == "CPUThrottlingHigh"
            assert alerts_json["logs"][0]["namespace"] == "product-triage"
            assert alerts_json["logs"][0]["pod"] == "aporiax-triage-xyz"

            triage_resp = client.post(
                "/api/agent/triage",
                json={
                    "incident_id": None,
                    "mode": "live",
                    "message": "Analyze this live CPU throttling alert.",
                    "live_alert": {
                        "alertname": "CPUThrottlingHigh",
                        "service_id": "aporiax-triage",
                        "severity": "warning",
                        "namespace": "product-triage",
                        "pod": "aporiax-triage-xyz",
                        "summary": "CPU throttling above 25%",
                        "description": "Container throttled",
                        "timestamp": "2026-12-30T08:00:00Z",
                    },
                },
            )
            assert triage_resp.status_code == 200
            tr_json = triage_resp.json()
            assert tr_json["incident_id"] is None
            assert tr_json["mode"] == "live"
            assert len(mock_provider.requests) == 1
            user_prompt = mock_provider.requests[0].messages[-1].content
            assert "[Active Live Alert Context]" in user_prompt
            assert "CPUThrottlingHigh" in user_prompt
            assert "product-triage" in user_prompt
            assert "aporiax-triage-xyz" in user_prompt
        finally:
            app.state.live_clients = prev_live_clients
            app.state.gateway = prev_gateway
            app.state.triage_rate_limiter = prev_limiter
