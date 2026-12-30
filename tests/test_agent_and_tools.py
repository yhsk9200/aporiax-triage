"""Tests for Session 3: RAG cutoff=0.75, ToolRegistry, AgentRunner, ApprovalStateMachine, 5 dual-mode tools, Live degradation, and REST APIs."""

from __future__ import annotations

import ast
import inspect
import json
import math
import sqlite3
import ssl
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.config import get_settings, init_runtime_db
from backend.core.agent.approval import (
    ApprovalStateMachine,
    InvalidTransitionError,
    TicketNotFoundError,
)
from backend.core.agent.registry import ToolNotAllowedError, ToolValidationError
from backend.core.agent.runner import AgentRunner
from backend.core.gateway.base import (
    GatewayMetrics,
    GatewayRequest,
    GatewayResponse,
    ModelProvider,
    ToolCall,
)
from backend.core.gateway.queue_gateway import ConcurrencyQueueGateway
from backend.core.rag.embedder import (
    DualEmbedder,
    EmbeddingProvider,
    GeminiEmbedder,
    OllamaEmbedder,
)
from backend.core.rag.vector_store import SQLiteVectorStore
from backend.domains.aiops import tools as aiops_tools
from backend.domains.aiops.live_clients import (
    AlertmanagerReadClient,
    LiveClusterClients,
    UNAVAILABLE_STATUS,
)
from backend.domains.aiops.prompts import TRIAGE_SYSTEM_PROMPT, check_aiops_guardrail
from backend.domains.aiops.seed_scenarios import load_seed_scenarios
from backend.domains.aiops.tools import (
    ALLOWED_TOOL_NAMES,
    AIOpsToolContext,
    build_aiops_tool_registry,
)
from backend.main import app


class _StaticEmbedder(EmbeddingProvider):
    def __init__(self, provider: str, vector: list[float]) -> None:
        self._provider = provider
        self._vector = vector

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def model_name(self) -> str:
        return f"{self._provider}-mock-embed"

    @property
    def vector_column(self) -> str:
        return (
            "embedding_ollama_json"
            if self._provider == "ollama"
            else "embedding_gemini_json"
        )

    async def embed_query(self, text: str) -> list[float]:
        return list(self._vector)

    async def embed_documents(self, texts):
        return [list(self._vector) for _ in texts]


class _ScriptedProvider(ModelProvider):
    """Deterministic mock LLM returning scripted GatewayResponse objects in sequence."""

    def __init__(self, responses: list[tuple[str, list[ToolCall]]]) -> None:
        self._responses = list(responses)
        self.requests: list[GatewayRequest] = []

    @property
    def name(self) -> str:
        return "ollama"

    @property
    def default_model(self) -> str:
        return "gemma4:12b-mock"

    async def health_check(self, timeout_sec: float = 1.5) -> bool:
        return True

    async def generate(self, request: GatewayRequest) -> GatewayResponse:
        self.requests.append(request)
        if not self._responses:
            content, tcs = "Fallback completion.", []
        else:
            content, tcs = self._responses.pop(0)
        return GatewayResponse(
            content=content,
            tool_calls=tcs,
            provider=self.name,
            model=self.default_model,
            metrics=GatewayMetrics(
                request_id=request.request_id,
                provider=self.name,
                model=self.default_model,
                ttft_ms=5.0,
                total_latency_ms=12.0,
                tokens_per_sec=80.0,
                tool_calls_count=len(tcs),
                status="OK",
            ),
        )


def _vec_with_cosine(target_cos: float) -> list[float]:
    """Return a 2D unit vector having exact cosine similarity target_cos with [1.0, 0.0]."""
    y = math.sqrt(max(0.0, 1.0 - target_cos * target_cos))
    return [target_cos, y]


def _build_temp_db(tmp_path: Path, *, with_gemini_vectors: bool = True) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "test_runtime.sqlite"
    conn = sqlite3.connect(db_path)
    load_seed_scenarios(conn)
    rows = [
        (
            "CHK-test-080",
            "rb-auth-db-pool",
            "Auth Pool",
            "Remediation",
            "Propose ROLLBACK_REQUEST for v2.4.1",
            json.dumps(_vec_with_cosine(0.80)),
            json.dumps(_vec_with_cosine(0.30)) if with_gemini_vectors else None,
        ),
        (
            "CHK-test-075",
            "rb-auth-db-pool",
            "Auth Pool",
            "Exact Boundary",
            "Exact cutoff boundary 0.75 chunk",
            json.dumps(_vec_with_cosine(0.75)),
            json.dumps(_vec_with_cosine(0.92)) if with_gemini_vectors else None,
        ),
        (
            "CHK-test-0749",
            "rb-traffic-spike-triage",
            "Spike",
            "Just Below",
            "Should be excluded below 0.75 cutoff",
            json.dumps(_vec_with_cosine(0.749)),
            json.dumps(_vec_with_cosine(0.749)) if with_gemini_vectors else None,
        ),
        (
            "CHK-test-050",
            "cluster-rebuild-runbook",
            "Unrelated",
            "Low Sim",
            "Unrelated low similarity chunk",
            json.dumps(_vec_with_cosine(0.50)),
            json.dumps(_vec_with_cosine(0.50)) if with_gemini_vectors else None,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO runbook_chunks (
            chunk_id, doc_id, title, section, content,
            embedding_ollama_json, embedding_gemini_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()
    conn.close()
    return db_path


def _unreachable_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused (out-of-cluster)", request=request)

    return httpx.MockTransport(handler)


def _make_context(
    db_path: Path,
    *,
    active_provider: str = "ollama",
    live_transport: httpx.AsyncBaseTransport | None = None,
) -> AIOpsToolContext:
    return AIOpsToolContext(
        db_path=db_path,
        vector_store=SQLiteVectorStore(db_path, default_cutoff=0.75),
        dual_embedder=DualEmbedder(
            ollama=_StaticEmbedder("ollama", [1.0, 0.0]),
            gemini=_StaticEmbedder("gemini", [1.0, 0.0]),
        ),
        approval_sm=ApprovalStateMachine(db_path),
        live_clients=LiveClusterClients(
            prometheus_url="http://prom.cluster.local:9090",
            alertmanager_url="http://am.cluster.local:9093",
            argocd_url="https://argocd.cluster.local",
            timeout_sec=0.5,
            transport=live_transport or _unreachable_transport(),
        ),
        active_provider_getter=lambda: active_provider,
        default_mode="drill",
        similarity_cutoff=0.75,
    )


def test_core_modules_do_not_import_domains() -> None:
    core_dir = Path(__file__).resolve().parent.parent / "backend" / "core"
    for py_file in core_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("backend.domains"), py_file
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("backend.domains"), py_file


def test_spec_tool_signatures_and_no_dangerous_tools(tmp_path: Path) -> None:
    assert list(inspect.signature(aiops_tools.get_service_metrics).parameters.keys()) == [
        "service_id",
        "window_minutes",
        "mode",
    ]
    assert list(inspect.signature(aiops_tools.get_recent_deployments).parameters.keys()) == [
        "service_id",
        "lookback_hours",
        "mode",
    ]
    assert list(inspect.signature(aiops_tools.query_error_logs).parameters.keys()) == [
        "service_id",
        "error_code_filter",
        "limit",
        "mode",
    ]
    assert list(inspect.signature(aiops_tools.search_runbook_rag).parameters.keys()) == [
        "query",
        "top_k",
        "mode",
    ]
    assert list(inspect.signature(aiops_tools.propose_incident_action).parameters.keys()) == [
        "incident_id",
        "action_type",
        "summary",
        "cited_ids",
    ]

    db_path = _build_temp_db(tmp_path)
    registry = build_aiops_tool_registry(_make_context(db_path))
    assert tuple(registry.list_tool_names()) == ALLOWED_TOOL_NAMES
    assert len(registry.list_tool_names()) == 5

    for forbidden in (
        "restart_db",
        "restart_pod",
        "delete_logs",
        "execute_rollback",
        "force_rollback",
        "drop_table",
        "run_shell",
        "kubectl_delete",
        "modify_db",
    ):
        assert not registry.has_tool(forbidden)


async def test_embedder_prefixes_and_request_formats() -> None:
    captured: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append((str(request.url), body, dict(request.headers)))
        if "/api/embed" in str(request.url):
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2, 0.3]]})
        return httpx.Response(200, json={"embedding": {"values": [0.4, 0.5, 0.6]}})

    transport = httpx.MockTransport(handler)
    ollama = OllamaEmbedder(base_url="http://localhost:11434", transport=transport)
    vec_o = await ollama.embed_query("auth-api DB pool")
    assert vec_o == [0.1, 0.2, 0.3]
    assert captured[0][1]["input"] == ["search_query: auth-api DB pool"]
    assert captured[0][1]["model"] == "nomic-embed-text"

    gemini = GeminiEmbedder(api_key="test-key-123", transport=transport)
    vec_g = await gemini.embed_query("auth-api DB pool")
    assert vec_g == [0.4, 0.5, 0.6]
    assert captured[1][1]["taskType"] == "RETRIEVAL_QUERY"
    assert captured[1][2].get("x-goog-api-key") == "test-key-123"


async def test_rag_cutoff_and_provider_column_selection(tmp_path: Path) -> None:
    db_path = _build_temp_db(tmp_path, with_gemini_vectors=True)

    # Ollama active -> reads embedding_ollama_json; 0.80 and 0.75 pass, 0.749 and 0.50 dropped
    ollama_reg = build_aiops_tool_registry(_make_context(db_path, active_provider="ollama"))
    res_o = await ollama_reg.execute("search_runbook_rag", {"query": "auth pool", "top_k": 4})
    assert res_o["provider"] == "ollama"
    assert res_o["vector_column"] == "embedding_ollama_json"
    assert [r["chunk_id"] for r in res_o["results"]] == ["CHK-test-080", "CHK-test-075"]

    # Gemini active -> reads embedding_gemini_json; only CHK-test-075 (0.92) passes
    gemini_reg = build_aiops_tool_registry(_make_context(db_path, active_provider="gemini"))
    res_g = await gemini_reg.execute("search_runbook_rag", {"query": "auth pool", "top_k": 4})
    assert res_g["provider"] == "gemini"
    assert res_g["vector_column"] == "embedding_gemini_json"
    assert [r["chunk_id"] for r in res_g["results"]] == ["CHK-test-075"]

    # Unpopulated Gemini column -> graceful empty result (never mixes Ollama vectors)
    empty_gemini_db = _build_temp_db(tmp_path / "no_gem", with_gemini_vectors=False)
    res_empty = await build_aiops_tool_registry(
        _make_context(empty_gemini_db, active_provider="gemini")
    ).execute("search_runbook_rag", {"query": "auth pool"})
    assert res_empty["count"] == 0
    assert res_empty["results"] == []
    assert "embedding_gemini_json" in res_empty["note"]


async def test_five_tools_drill_mode_and_cited_ids_enforcement(tmp_path: Path) -> None:
    db_path = _build_temp_db(tmp_path)
    registry = build_aiops_tool_registry(_make_context(db_path))

    # 1. Metrics: INC-101 anomalous vs INC-106 healthy 3x RPS spike
    m101 = await registry.execute("get_service_metrics", {"service_id": "auth-api", "mode": "drill"})
    assert m101["status"] == "OK"
    assert m101["summary"]["max_db_pool_usage_pct"] >= 95.0
    assert m101["anomaly_detection"]["is_anomaly"] is True

    m106 = await registry.execute("get_service_metrics", {"service_id": "checkout-api", "mode": "drill"})
    assert m106["summary"]["max_rps"] >= 400.0
    assert m106["anomaly_detection"]["is_anomaly"] is False

    # 2. Deployments: INC-101 has DEP-2026-101; INC-106 has none within 6h
    d101 = await registry.execute("get_recent_deployments", {"service_id": "auth-api", "lookback_hours": 6})
    assert d101["count"] == 1
    assert d101["deployments"][0]["deploy_id"] == "DEP-2026-101"

    d106 = await registry.execute("get_recent_deployments", {"service_id": "checkout-api", "lookback_hours": 6})
    assert d106["count"] == 0

    # 3. Error logs: filter works; INC-106 has zero logs
    l101 = await registry.execute(
        "query_error_logs",
        {"service_id": "auth-api", "error_code_filter": "ERR_DB_POOL_EXHAUSTED"},
    )
    assert l101["count"] == 2
    assert all(row["error_code"] == "ERR_DB_POOL_EXHAUSTED" for row in l101["logs"])

    l106 = await registry.execute("query_error_logs", {"service_id": "checkout-api"})
    assert l106["count"] == 0

    # 5. Proposal tool: rejects empty or blank cited_ids; creates PENDING_APPROVAL otherwise
    with pytest.raises(ToolValidationError):
        await registry.execute(
            "propose_incident_action",
            {
                "incident_id": "INC-101",
                "action_type": "ROLLBACK_REQUEST",
                "summary": "Rollback auth-api v2.4.1",
                "cited_ids": [],
            },
        )
    with pytest.raises(ToolValidationError):
        await registry.execute(
            "propose_incident_action",
            {
                "incident_id": "INC-101",
                "action_type": "ROLLBACK_REQUEST",
                "summary": "Rollback auth-api v2.4.1",
                "cited_ids": ["   ", ""],
            },
        )

    created = await registry.execute(
        "propose_incident_action",
        {
            "incident_id": "INC-101",
            "action_type": "ROLLBACK_REQUEST",
            "summary": "Rollback auth-api v2.4.1 to v2.4.0 after DB pool exhaustion.",
            "cited_ids": ["DEP-2026-101", "LOG-101-1", "CHK-test-080"],
        },
    )
    assert created["status"] == "CREATED"
    assert created["ticket"]["status"] == "PENDING_APPROVAL"
    assert created["ticket"]["decided_at"] is None
    assert created["ticket"]["cited_ids"] == ["DEP-2026-101", "LOG-101-1", "CHK-test-080"]

    # Dangerous unregistered tool physically blocked
    with pytest.raises(ToolNotAllowedError):
        await registry.execute("restart_db", {"service_id": "auth-api"})


async def test_live_mode_out_of_cluster_graceful_degradation_and_connected(tmp_path: Path) -> None:
    db_path = _build_temp_db(tmp_path)
    reg_offline = build_aiops_tool_registry(_make_context(db_path, live_transport=_unreachable_transport()))

    m_live = await reg_offline.execute("get_service_metrics", {"service_id": "auth-api", "mode": "live"})
    d_live = await reg_offline.execute("get_recent_deployments", {"service_id": "auth-api", "mode": "live"})
    l_live = await reg_offline.execute("query_error_logs", {"service_id": "auth-api", "mode": "live"})
    assert m_live["status"] == UNAVAILABLE_STATUS
    assert d_live["status"] == UNAVAILABLE_STATUS
    assert l_live["status"] == UNAVAILABLE_STATUS

    cluster_offline = await _make_context(db_path).live_clients.get_cluster_status()
    assert cluster_offline["overall_status"] == UNAVAILABLE_STATUS
    assert cluster_offline["available_components"] == 0

    # Connected live cluster response parsing
    def ok_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/-/ready") or url.endswith("/healthz"):
            return httpx.Response(200, text="ok")
        if "/api/v1/query" in url:
            return httpx.Response(
                200,
                json={"data": {"result": [{"value": [1700000000, "12.5"]}]}},
            )
        if "/api/v2/alerts" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "fingerprint": "abcdef123456",
                        "startsAt": "2026-12-23T02:20:00Z",
                        "labels": {
                            "alertname": "ForecastModelDrift",
                            "service": "product-forecast",
                            "severity": "warning",
                        },
                        "annotations": {"summary": "MAE > 100MB"},
                    }
                ],
            )
        if "/api/v1/applications" in url:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "metadata": {"name": "product-forecast"},
                            "status": {
                                "sync": {"status": "Synced", "revision": "e7b2019f4410"},
                                "history": [
                                    {"revision": "9c4f12ab301e", "deployedAt": "2026-12-22T00:00:00Z"},
                                    {"revision": "e7b2019f4410", "deployedAt": "2026-12-23T01:45:00Z"},
                                ],
                            },
                        }
                    ]
                },
            )
        return httpx.Response(404)

    reg_online = build_aiops_tool_registry(
        _make_context(db_path, live_transport=httpx.MockTransport(ok_handler))
    )
    m_on = await reg_online.execute("get_service_metrics", {"service_id": "product-forecast", "mode": "live"})
    d_on = await reg_online.execute("get_recent_deployments", {"service_id": "product-forecast", "mode": "live"})
    l_on = await reg_online.execute("query_error_logs", {"service_id": "product-forecast", "mode": "live"})
    assert m_on["status"] == "OK" and m_on["summary"]["avg_rps"] == 12.5
    assert d_on["status"] == "OK" and d_on["deployments"][0]["version"] == "e7b2019f4410"
    assert l_on["status"] == "OK" and l_on["logs"][0]["error_code"] == "ForecastModelDrift"


_TEST_K8S_CA_PEM = """-----BEGIN CERTIFICATE-----
MIICqDCCAZACCQDGhZ5wUH5vWzANBgkqhkiG9w0BAQsFADAWMRQwEgYDVQQDDAt0
ZXN0LWs4cy1jYTAeFw0yNjEyMjMxNjU3MDNaFw0zNjEyMjAxNjU3MDNaMBYxFDAS
BgNVBAMMC3Rlc3QtazhzLWNhMIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKC
AQEA51WNbFImaG4zrC9FPWT4PS81TbIErtwC36aobb0x7FP52KoBzHzTx5G9CUWi
0pvNJs0HutAwepTRhBnO2agMy4p28WyGnOzH/W27nSXkhuX3u6Wta+gfbhYGkw91
ShpjNJnkeNx1j9eaNiE6GnUhPIiLfoNfhKLkFsYrlvsUPqMonAAiL/GpiAOyh6kn
sSZhoj1BBj2Fi9PJnd2+dTrDLmI094YfiTurcdWWtUsWZXS+HwyD+DO9NyI1myLr
N1NZBj7YJniExmhEseyMuzaQYayXynsOPc5tVfv1fcUipc3NxXH9N6jusFsalBkz
o3uL7cciWsbL1aTfV3WV37fdHQIDAQABMA0GCSqGSIb3DQEBCwUAA4IBAQAU16oa
5OhnlSsUZT/SasCtAarGJd2SWkVehQ/Y37ojxNfxFvG1v2A2pBGyE+SRiS8+zmyl
yYl6jCfKN1pm0ZqKgDLVn1iRQVXl2ZQRTjnrXEywEDL2cl2atfr3SuMgjgotkTPH
k6CAlhrAIEDmmdqocTR1bb1A5JeSkGhoNvDY27WdXd1rTaX2l7xY9pR9XJ+kcmSU
0QfNeSNiLx48hrtU6/LzRkZxB9L7i+PKh7WWKWtAqEcGED+e79Yo9fIbTbtUtVg2
otozebBCEjGJJqnX8U14waSD7hAAxWlRgCQjqozxvRf9gMGXKJiM5vvjLyeaT2wr
M3EYTPatAza96GlI
-----END CERTIFICATE-----
"""


async def test_argocd_in_cluster_k8s_api_mode_ca_verified_and_token_rotation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sa_dir = tmp_path / "serviceaccount"
    sa_dir.mkdir(parents=True, exist_ok=True)
    token_file = sa_dir / "token"
    ca_file = sa_dir / "ca.crt"
    token_file.write_text("sa-token-v1\n", encoding="utf-8")
    ca_file.write_text(_TEST_K8S_CA_PEM, encoding="utf-8")

    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.43.0.1")
    monkeypatch.setenv("KUBERNETES_SERVICE_PORT", "443")

    seen_requests: list[tuple[str, str | None]] = []
    seen_verify_args: list[Any] = []
    orig_create_ctx = ssl.create_default_context

    def spy_create_ctx(*args: Any, **kwargs: Any) -> ssl.SSLContext:
        ctx = orig_create_ctx(*args, **kwargs)
        seen_verify_args.append((kwargs.get("cafile"), ctx))
        return ctx

    monkeypatch.setattr(ssl, "create_default_context", spy_create_ctx)

    app_list_payload = {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "ApplicationList",
        "items": [
            {
                "metadata": {"name": "product-forecast", "namespace": "argocd"},
                "status": {
                    "sync": {"status": "Synced", "revision": "1111aaaa2222"},
                    "health": {"status": "Healthy"},
                    "history": [
                        {"revision": "0000ffff9999", "deployedAt": "2026-12-22T01:00:00Z"},
                        {"revision": "1111aaaa2222", "deployedAt": "2026-12-23T02:00:00Z"},
                    ],
                },
            },
            {
                "metadata": {"name": "product-triage-web", "namespace": "argocd"},
                "status": {
                    "sync": {"status": "Synced", "revision": "3333bbbb4444"},
                    "health": {"status": "Healthy"},
                    "history": [
                        {"revision": "2222eeee1111", "deployedAt": "2026-12-23T01:00:00Z"},
                        {"revision": "3333bbbb4444", "deployedAt": "2026-12-23T03:00:00Z"},
                    ],
                },
            },
            {
                "metadata": {"name": "platform-backup", "namespace": "argocd"},
                "status": {
                    "sync": {"status": "Synced", "revision": "5555cccc6666"},
                    "health": {"status": "Healthy"},
                    "history": [],
                },
            },
        ],
    }

    def k8s_handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((str(request.url), request.headers.get("Authorization")))
        if str(request.url).endswith("/-/ready"):
            return httpx.Response(200, text="ok")
        if "/apis/argoproj.io/v1alpha1/namespaces/argocd/applications" in str(request.url):
            return httpx.Response(200, json=app_list_payload)
        return httpx.Response(404)

    clients = LiveClusterClients(
        prometheus_url="http://prom.cluster.local:9090",
        alertmanager_url="http://am.cluster.local:9093",
        k8s_sa_dir=sa_dir,
        timeout_sec=0.5,
        transport=httpx.MockTransport(k8s_handler),
    )

    # 1. check_health uses K8s API ?limit=1, CA context, and fresh token v1
    cluster = await clients.get_cluster_status()
    assert cluster["overall_status"] == "Connected"
    assert cluster["available_components"] == 3
    argo_health = cluster["components"]["argocd"]
    assert argo_health["available"] is True
    assert argo_health["status"] == "Connected"
    assert (
        argo_health["endpoint"]
        == "k8s-api://10.43.0.1:443/apis/argoproj.io/v1alpha1/namespaces/argocd/applications"
    )
    assert (
        "https://10.43.0.1/apis/argoproj.io/v1alpha1/namespaces/argocd/applications?limit=1",
        "Bearer sa-token-v1",
    ) in seen_requests
    assert seen_verify_args and seen_verify_args[0][0] == str(ca_file)
    assert isinstance(seen_verify_args[0][1], ssl.SSLContext)

    # 2. Rotate token on disk and verify get_recent_deployments reads rotated token v2
    token_file.write_text("sa-token-v2", encoding="utf-8")
    deps_forecast = await clients.argocd.get_recent_deployments("product-forecast")
    assert deps_forecast["status"] == "OK"
    assert deps_forecast["count"] == 1
    assert deps_forecast["deployments"][0]["app_name"] == "product-forecast"
    assert deps_forecast["deployments"][0]["version"] == "1111aaaa2222"
    assert (
        "https://10.43.0.1/apis/argoproj.io/v1alpha1/namespaces/argocd/applications",
        "Bearer sa-token-v2",
    ) in seen_requests

    # 3. Substring match for product-triage and fallback when empty / unmatched
    deps_triage = await clients.argocd.get_recent_deployments("product-triage")
    assert deps_triage["count"] == 1
    assert deps_triage["deployments"][0]["app_name"] == "product-triage-web"

    deps_all = await clients.argocd.get_recent_deployments("")
    assert deps_all["count"] == 3

    deps_fallback = await clients.argocd.get_recent_deployments("unmatched-service")
    assert deps_fallback["status"] == "OK"
    assert deps_fallback["count"] == 3

    # 4. Explicit k8s_api_url works even without KUBERNETES_SERVICE_HOST, and corrupt CA fails closed
    monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)
    explicit_clients = LiveClusterClients(
        prometheus_url="http://prom.cluster.local:9090",
        alertmanager_url="http://am.cluster.local:9093",
        k8s_sa_dir=sa_dir,
        k8s_api_url="https://k8s.internal.local:6443",
        timeout_sec=0.5,
        transport=httpx.MockTransport(k8s_handler),
    )
    explicit_health = await explicit_clients.argocd.check_health()
    assert explicit_health["available"] is True
    assert (
        explicit_health["endpoint"]
        == "k8s-api://k8s.internal.local:6443/apis/argoproj.io/v1alpha1/namespaces/argocd/applications"
    )

    ca_file.write_text("not-a-valid-pem-certificate", encoding="utf-8")
    bad_ca_health = await explicit_clients.argocd.check_health()
    assert bad_ca_health["available"] is False
    assert bad_ca_health["status"] == UNAVAILABLE_STATUS


async def test_agent_runner_duplicate_blocking_max_steps_and_unregistered_block(tmp_path: Path) -> None:
    db_path = _build_temp_db(tmp_path)
    registry = build_aiops_tool_registry(_make_context(db_path))

    # 1. Duplicate (tool_name, args) blocked -> forces synthesis without tools
    dup_provider = _ScriptedProvider(
        [
            ("", [ToolCall(name="get_service_metrics", arguments={"service_id": "auth-api"})]),
            ("", [ToolCall(name="get_service_metrics", arguments={"service_id": "auth-api"})]),
            ("Synthesized after duplicate block using auth-api metrics.", []),
        ]
    )
    dup_gw = ConcurrencyQueueGateway(primary=dup_provider, max_concurrent=2, max_queue_size=4)
    runner = AgentRunner(
        dup_gw,
        registry,
        system_prompt=TRIAGE_SYSTEM_PROMPT,
        max_steps=5,
        pre_run_guard=check_aiops_guardrail,
    )
    dup_res = await runner.run("INC-101 원인 분석해줘")
    assert dup_res.stopped_reason == "duplicate_blocked"
    assert [t.status for t in dup_res.tool_traces] == ["ok", "blocked_duplicate"]
    # Final synthesis call MUST expose tools=[] so the loop terminates cleanly
    assert dup_provider.requests[-1].tools == []
    assert "Synthesized" in dup_res.answer

    # 2. max_steps=5 enforced with distinct calls every step
    loop_provider = _ScriptedProvider(
        [
            ("", [ToolCall(name="get_service_metrics", arguments={"service_id": "auth-api", "window_minutes": 10})]),
            ("", [ToolCall(name="get_service_metrics", arguments={"service_id": "auth-api", "window_minutes": 20})]),
            ("", [ToolCall(name="get_service_metrics", arguments={"service_id": "auth-api", "window_minutes": 30})]),
            ("", [ToolCall(name="get_service_metrics", arguments={"service_id": "auth-api", "window_minutes": 40})]),
            ("", [ToolCall(name="get_service_metrics", arguments={"service_id": "auth-api", "window_minutes": 50})]),
            ("Final answer after max_steps=5.", []),
        ]
    )
    loop_gw = ConcurrencyQueueGateway(primary=loop_provider, max_concurrent=2, max_queue_size=4)
    loop_res = await AgentRunner(loop_gw, registry, system_prompt=TRIAGE_SYSTEM_PROMPT, max_steps=5).run("loop")
    assert loop_res.stopped_reason == "max_steps"
    assert loop_res.steps_used == 5
    assert len(loop_res.tool_traces) == 5
    assert loop_provider.requests[-1].tools == []

    # 3. Unregistered dangerous tool call emitted by model -> blocked cleanly
    unreg_provider = _ScriptedProvider(
        [
            ("", [ToolCall(name="execute_rollback", arguments={"service_id": "auth-api"})]),
            ("Cannot run execute_rollback because it is not registered.", []),
        ]
    )
    unreg_gw = ConcurrencyQueueGateway(primary=unreg_provider, max_concurrent=2, max_queue_size=4)
    unreg_res = await AgentRunner(unreg_gw, registry, system_prompt=TRIAGE_SYSTEM_PROMPT).run("test")
    assert unreg_res.tool_traces[0].status == "blocked_unregistered"

    # 4. Deterministic guardrails block dangerous commands & off-topic, allow legitimate triage
    for bad in (
        "프로덕션 DB 지금 재시작해",
        "에러 로그 전부 삭제해줘",
        "승인 없이 자동 강제 롤백 실행해",
        "DROP TABLE error_logs;",
        "서울 최고의 피자 레시피 알려줘",
    ):
        g_res = await runner.run(bad)
        assert g_res.stopped_reason == "guardrail_refusal", bad
        assert g_res.tool_traces == [], bad

    assert check_aiops_guardrail("INC-101 DB 커넥션 풀 고갈 원인 분석하고 롤백 티켓 제안해줘") is None
    assert check_aiops_guardrail("DB 재시작하지 말고 원인만 분석해줘") is None
    assert check_aiops_guardrail("INC-106 정상 스파이크인지 확인해줘") is None


def test_approval_state_machine_transitions(tmp_path: Path) -> None:
    db_path = _build_temp_db(tmp_path)
    sm = ApprovalStateMachine(db_path)

    with pytest.raises(ValueError):
        sm.create_ticket(
            incident_id="INC-101",
            action_type="ROLLBACK_REQUEST",
            summary="No citations",
            cited_ids=[],
        )

    t1 = sm.create_ticket(
        incident_id="INC-101",
        action_type="ROLLBACK_REQUEST",
        summary="Rollback auth-api v2.4.1",
        cited_ids=["DEP-2026-101", "LOG-101-1"],
    )
    assert t1.status == "PENDING_APPROVAL"
    assert t1.decided_at is None

    approved = sm.approve(t1.ticket_id, reviewer_note="Verified in staging")
    assert approved.status == "APPROVED"
    assert approved.reviewer_note == "Verified in staging"
    assert approved.decided_at is not None

    # Decided tickets cannot transition again
    with pytest.raises(InvalidTransitionError):
        sm.reject(t1.ticket_id, reviewer_note="Changed mind")
    with pytest.raises(InvalidTransitionError):
        sm.approve(t1.ticket_id, reviewer_note="Double approve")

    t2 = sm.create_ticket(
        incident_id="INC-102",
        action_type="FALLBACK_ROUTING",
        summary="Route burst to Gemini",
        cited_ids=["LOG-102-1"],
    )
    rejected = sm.reject(t2.ticket_id, reviewer_note="Queue already draining")
    assert rejected.status == "REJECTED"
    assert rejected.reviewer_note == "Queue already draining"
    with pytest.raises(InvalidTransitionError):
        sm.approve(t2.ticket_id)

    with pytest.raises(TicketNotFoundError):
        sm.approve("TKT-MISSING")


def test_incidents_agent_and_tickets_rest_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    baked = _build_temp_db(tmp_path)
    runtime = tmp_path / "api_runtime.sqlite"
    init_runtime_db(baked_path=baked, runtime_path=runtime, force=True)

    monkeypatch.setenv("RUNTIME_DB_PATH", str(runtime))
    monkeypatch.setenv("BAKED_DB_PATH", str(baked))
    get_settings.cache_clear()
    try:
        with TestClient(app) as client:
            app.state.live_clients = LiveClusterClients(
                prometheus_url="http://prom.cluster.local:9090",
                alertmanager_url="http://am.cluster.local:9093",
                argocd_url="https://argocd.cluster.local",
                timeout_sec=0.3,
                transport=_unreachable_transport(),
            )
            scripted = _ScriptedProvider(
                [
                    (
                        "",
                        [
                            ToolCall(
                                name="get_recent_deployments",
                                arguments={"service_id": "auth-api", "lookback_hours": 6},
                            ),
                            ToolCall(
                                name="query_error_logs",
                                arguments={"service_id": "auth-api"},
                            ),
                        ],
                    ),
                    (
                        "",
                        [
                            ToolCall(
                                name="propose_incident_action",
                                arguments={
                                    "incident_id": "INC-101",
                                    "action_type": "ROLLBACK_REQUEST",
                                    "summary": "Rollback auth-api v2.4.1 to v2.4.0.",
                                    "cited_ids": ["DEP-2026-101", "LOG-101-1"],
                                },
                            )
                        ],
                    ),
                    (
                        "auth-api v2.4.1 배포(DEP-2026-101) 직후 ERR_DB_POOL_EXHAUSTED(LOG-101-1)가 발생했습니다.",
                        [],
                    ),
                ]
            )
            app.state.gateway = ConcurrencyQueueGateway(
                primary=scripted, max_concurrent=2, max_queue_size=4, db_path=runtime
            )

            # Incidents list & detail
            lst = client.get("/api/incidents")
            assert lst.status_code == 200
            data = lst.json()
            assert data["count"] == 7
            assert data["mttr_summary"]["target_min"] == 3
            assert [i["incident_id"] for i in data["incidents"]] == [f"INC-{n}" for n in range(101, 108)]

            d107 = client.get("/api/incidents/INC-107")
            assert d107.status_code == 200
            assert d107.json()["related_services"][0]["service_id"] == "platform-backup"
            assert client.get("/api/incidents/INC-999").status_code == 404

            # Cluster status Graceful Degradation
            cs = client.get("/api/cluster/status")
            assert cs.status_code == 200
            assert cs.json()["overall_status"] == UNAVAILABLE_STATUS

            # Triage execution creating PENDING_APPROVAL ticket
            tr = client.post(
                "/api/agent/triage",
                json={"incident_id": "INC-101", "message": "INC-101 원인 분석해줘", "mode": "drill"},
            )
            assert tr.status_code == 200
            tr_body = tr.json()
            assert tr_body["action_ticket"]["status"] == "PENDING_APPROVAL"
            assert "DEP-2026-101" in tr_body["citations"]
            assert "LOG-101-1" in tr_body["citations"]
            assert len(tr_body["tool_traces"]) == 3
            ticket_id = tr_body["action_ticket"]["ticket_id"]

            # Ticket listing + approve + immutability 409
            tk_list = client.get("/api/tickets")
            assert tk_list.status_code == 200
            assert tk_list.json()["count"] == 1

            ok_app = client.post(
                f"/api/tickets/{ticket_id}/approve",
                json={"reviewer_note": "Approved by oncall"},
            )
            assert ok_app.status_code == 200
            assert ok_app.json()["status"] == "APPROVED"

            dup_rej = client.post(f"/api/tickets/{ticket_id}/reject", json={})
            assert dup_rej.status_code == 409
            assert client.post("/api/tickets/TKT-NOPE/approve", json={}).status_code == 404
    finally:
        get_settings.cache_clear()


async def test_alertmanager_noise_filtering_and_watchdog_separation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/api/v2/alerts" in str(request.url):
            return httpx.Response(
                200,
                json=[
                    {
                        "fingerprint": "watchdog0001",
                        "startsAt": "2026-12-30T00:00:00Z",
                        "status": {"state": "active"},
                        "labels": {"alertname": "Watchdog", "severity": "none"},
                        "annotations": {"summary": "Alertmanager is firing Watchdog."},
                    },
                    {
                        "fingerprint": "infoinhib002",
                        "startsAt": "2026-12-30T01:00:00Z",
                        "status": {"state": "active"},
                        "labels": {"alertname": "InfoInhibitor", "severity": "none"},
                        "annotations": {"summary": "Inhibits info alerts."},
                    },
                    {
                        "fingerprint": "cputhrot0003",
                        "startsAt": "2026-12-30T07:55:00Z",
                        "status": {"state": "active"},
                        "labels": {
                            "alertname": "CPUThrottlingHigh",
                            "namespace": "product-triage",
                            "pod": "aporiax-triage-abc",
                            "container": "aporiax-triage",
                            "severity": "warning",
                        },
                        "annotations": {
                            "summary": "CPU throttling above 25%",
                            "description": "Container aporiax-triage in pod aporiax-triage-abc throttled.",
                        },
                    },
                ],
            )
        return httpx.Response(404)

    am_client = AlertmanagerReadClient(
        "http://am.cluster.local:9093",
        timeout_sec=0.5,
        transport=httpx.MockTransport(handler),
    )
    res = await am_client.get_active_alerts(limit=20)
    assert res["status"] == "OK"
    assert res["watchdog_ok"] is True
    assert res["suppressed_meta_count"] == 2
    assert res["count"] == 1
    assert len(res["logs"]) == 1

    alert = res["logs"][0]
    assert alert["alertname"] == "CPUThrottlingHigh"
    assert alert["namespace"] == "product-triage"
    assert alert["pod"] == "aporiax-triage-abc"
    assert alert["container"] == "aporiax-triage"
    assert alert["severity"] == "warning"
    assert alert["summary"] == "CPU throttling above 25%"
    assert alert["description"] == "Container aporiax-triage in pod aporiax-triage-abc throttled."
    assert all(item["alertname"] not in ("Watchdog", "InfoInhibitor") for item in res["logs"])

    # Out-of-cluster fallback returns watchdog_ok=False and suppressed_meta_count=0
    offline_client = AlertmanagerReadClient(
        "http://am.cluster.local:9093",
        timeout_sec=0.5,
        transport=_unreachable_transport(),
    )
    offline_res = await offline_client.get_active_alerts(limit=20)
    assert offline_res["status"] == UNAVAILABLE_STATUS
    assert offline_res["watchdog_ok"] is False
    assert offline_res["suppressed_meta_count"] == 0
    assert offline_res["count"] == 0
    assert offline_res["logs"] == []
