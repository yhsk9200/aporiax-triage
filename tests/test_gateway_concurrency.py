"""Tests for Session 2: Model Gateway providers, concurrency queue, circuit breaker, and API."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import ASGITransport

from backend.core.gateway.base import (
    ChatMessage,
    GatewayMetrics,
    GatewayRequest,
    GatewayResponse,
    MacHostUnreachableError,
    ModelProvider,
    ProviderExecutionError,
    ProviderUnavailableError,
    QueueFullError,
    ToolCall,
    ToolDefinition,
)
from backend.core.gateway.gemini_provider import (
    GeminiProvider,
    _parse_gemini_parts,
    _to_gemini_payload,
)
from backend.core.gateway.ollama_provider import OllamaProvider, parse_fallback_tool_calls
from backend.core.gateway.queue_gateway import ConcurrencyQueueGateway
from backend.main import app


class MockProvider(ModelProvider):
    """Deterministic async mock provider with in-flight tracking."""

    def __init__(
        self,
        name: str = "ollama",
        model: str = "gemma4:12b",
        *,
        latency_sec: float = 0.05,
        healthy: bool = True,
        fail_exc: Exception | None = None,
        on_enter: Any | None = None,
    ) -> None:
        self._name = name
        self._model = model
        self.latency_sec = latency_sec
        self.healthy = healthy
        self.fail_exc = fail_exc
        self.on_enter = on_enter

        self.in_flight = 0
        self.peak_in_flight = 0
        self.call_count = 0
        self.health_check_count = 0
        self.received_models: list[str | None] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def default_model(self) -> str:
        return self._model

    async def health_check(self, timeout_sec: float = 1.5) -> bool:
        self.health_check_count += 1
        return self.healthy

    async def generate(self, request: GatewayRequest) -> GatewayResponse:
        self.call_count += 1
        self.received_models.append(request.model)
        if self.on_enter is not None:
            self.on_enter(request)
        self.in_flight += 1
        self.peak_in_flight = max(self.peak_in_flight, self.in_flight)
        t0 = time.perf_counter()
        try:
            await asyncio.sleep(self.latency_sec)
            if self.fail_exc is not None:
                raise self.fail_exc
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return GatewayResponse(
                content=f"response from {self._name}",
                provider=self._name,
                model=request.model or self._model,
                metrics=GatewayMetrics(
                    request_id=request.request_id,
                    provider=self._name,
                    model=request.model or self._model,
                    ttft_ms=round(elapsed_ms * 0.4, 2),
                    total_latency_ms=round(elapsed_ms, 2),
                    tokens_per_sec=50.0,
                    status="OK",
                ),
            )
        finally:
            self.in_flight -= 1


def _make_request(req_id: str, model: str | None = None) -> GatewayRequest:
    return GatewayRequest(
        request_id=req_id,
        model=model,
        messages=[ChatMessage(role="user", content="Check INC-101 latency")],
    )


async def test_max_concurrent_enforced_and_queue_wait_measured(tmp_path: Path) -> None:
    db_path = tmp_path / "runtime.sqlite"
    primary = MockProvider("ollama", "gemma4:12b", latency_sec=0.08)
    fallback = MockProvider("gemini", "gemini-2.5-flash", latency_sec=0.02)
    gw = ConcurrencyQueueGateway(
        primary=primary,
        fallback=fallback,
        max_concurrent=2,
        max_queue_size=10,
        queue_timeout_ms=2000,
        db_path=db_path,
    )

    responses = await asyncio.gather(*[gw.generate(_make_request(f"r-{i}")) for i in range(6)])

    assert len(responses) == 6
    assert all(r.provider == "ollama" for r in responses)
    assert all(not r.metrics.fallback_triggered for r in responses)

    # Hard concurrency invariant
    assert primary.peak_in_flight == 2
    assert gw.peak_active_slots == 2
    assert gw.peak_queue_depth == 4
    assert fallback.call_count == 0

    # Zero counter leak after burst completes
    assert gw.active_slots == 0
    assert gw.queue_depth == 0

    # At least 4 requests waited in the queue (> 50ms)
    waited = [r.metrics.queue_wait_ms for r in responses if r.metrics.queue_wait_ms > 50.0]
    assert len(waited) == 4

    # All 6 rows persisted to SQLite gateway_request_logs
    conn = sqlite3.connect(db_path)
    count = conn.execute("SELECT COUNT(*) FROM gateway_request_logs").fetchone()[0]
    conn.close()
    assert count == 6


async def test_queue_timeout_triggers_gemini_fallback(tmp_path: Path) -> None:
    db_path = tmp_path / "runtime.sqlite"
    primary = MockProvider("ollama", "gemma4:12b", latency_sec=0.25)
    fallback = MockProvider("gemini", "gemini-2.5-flash", latency_sec=0.01)
    gw = ConcurrencyQueueGateway(
        primary=primary,
        fallback=fallback,
        max_concurrent=1,
        max_queue_size=5,
        queue_timeout_ms=80,
        db_path=db_path,
    )

    responses = await asyncio.gather(
        *[gw.generate(_make_request(f"qt-{i}", model="gemma4:12b")) for i in range(4)]
    )

    primary_res = [r for r in responses if r.provider == "ollama"]
    fallback_res = [r for r in responses if r.provider == "gemini"]

    assert len(primary_res) == 1
    assert len(fallback_res) == 3
    for r in fallback_res:
        assert r.metrics.fallback_triggered is True
        assert r.metrics.fallback_reason == "QUEUE_TIMEOUT"
        assert r.metrics.status == "FALLBACK_OK"
        assert r.metrics.queue_wait_ms >= 60.0
    # Fallback must NOT receive primary-specific model name
    assert all(m is None for m in fallback.received_models)

    assert gw.active_slots == 0
    assert gw.queue_depth == 0


async def test_mac_host_unreachable_circuit_breaker_and_recovery(tmp_path: Path) -> None:
    db_path = tmp_path / "runtime.sqlite"
    primary = MockProvider("ollama", "gemma4:12b", healthy=False)
    fallback = MockProvider("gemini", "gemini-2.5-flash", latency_sec=0.01)
    gw = ConcurrencyQueueGateway(
        primary=primary,
        fallback=fallback,
        max_concurrent=2,
        max_queue_size=4,
        queue_timeout_ms=500,
        db_path=db_path,
    )

    res = await gw.generate(_make_request("cb-1"))
    assert res.provider == "gemini"
    assert res.metrics.fallback_triggered is True
    assert res.metrics.fallback_reason == "MAC_HOST_UNREACHABLE"
    assert primary.call_count == 0
    assert gw.circuit_state == "OPEN"
    assert gw.get_status().active_provider == "gemini"
    assert gw.active_slots == 0
    assert gw.queue_depth == 0

    # When Mac host comes back online, circuit closes and primary serves again
    primary.healthy = True
    res2 = await gw.generate(_make_request("cb-2"))
    assert res2.provider == "ollama"
    assert res2.metrics.fallback_triggered is False
    assert gw.circuit_state == "CLOSED"
    assert gw.get_status().active_provider == "ollama"


async def test_queue_full_429_and_no_counter_leak(tmp_path: Path) -> None:
    db_path = tmp_path / "runtime.sqlite"
    primary = MockProvider("ollama", "gemma4:12b", latency_sec=0.15)
    fallback = MockProvider("gemini", "gemini-2.5-flash", latency_sec=0.01)
    gw = ConcurrencyQueueGateway(
        primary=primary,
        fallback=fallback,
        max_concurrent=2,
        max_queue_size=2,
        queue_timeout_ms=2000,
        queue_full_policy="reject",
        db_path=db_path,
    )

    results = await asyncio.gather(
        *[gw.generate(_make_request(f"qf-{i}")) for i in range(7)],
        return_exceptions=True,
    )

    ok_res = [r for r in results if isinstance(r, GatewayResponse)]
    errs = [r for r in results if isinstance(r, QueueFullError)]
    assert len(ok_res) == 4  # 2 active + 2 queued
    assert len(errs) == 3
    assert all(e.http_status == 429 and e.code == "QUEUE_FULL" for e in errs)

    # Ensure zero leak and SQLite logged the 429 rejections
    assert gw.active_slots == 0
    assert gw.queue_depth == 0
    assert gw.get_status().total_rejected_429 == 3

    conn = sqlite3.connect(db_path)
    rejected_rows = conn.execute(
        "SELECT COUNT(*) FROM gateway_request_logs WHERE status = 'QUEUE_FULL'"
    ).fetchone()[0]
    conn.close()
    assert rejected_rows == 3


async def test_queue_full_fallback_policy(tmp_path: Path) -> None:
    primary = MockProvider("ollama", "gemma4:12b", latency_sec=0.12)
    fallback = MockProvider("gemini", "gemini-2.5-flash", latency_sec=0.01)
    gw = ConcurrencyQueueGateway(
        primary=primary,
        fallback=fallback,
        max_concurrent=1,
        max_queue_size=1,
        queue_timeout_ms=1000,
        queue_full_policy="fallback",
    )

    results = await asyncio.gather(*[gw.generate(_make_request(f"qff-{i}")) for i in range(4)])
    fb = [r for r in results if r.metrics.fallback_reason == "QUEUE_FULL"]
    assert len(fb) == 2
    assert all(r.provider == "gemini" and r.metrics.fallback_triggered for r in fb)
    assert gw.active_slots == 0
    assert gw.queue_depth == 0


async def test_primary_error_releases_slot_before_fallback() -> None:
    observed_active_during_fallback: list[int] = []
    primary = MockProvider(
        "ollama",
        "gemma4:12b",
        latency_sec=0.01,
        fail_exc=ProviderExecutionError("CUDA/Metal OOM"),
    )
    gw_holder: dict[str, ConcurrencyQueueGateway] = {}

    def _capture(_req: GatewayRequest) -> None:
        observed_active_during_fallback.append(gw_holder["gw"].active_slots)

    fallback = MockProvider("gemini", "gemini-2.5-flash", latency_sec=0.01, on_enter=_capture)
    gw = ConcurrencyQueueGateway(
        primary=primary,
        fallback=fallback,
        max_concurrent=1,
        max_queue_size=2,
        queue_timeout_ms=500,
    )
    gw_holder["gw"] = gw

    res = await gw.generate(_make_request("err-1"))
    assert res.provider == "gemini"
    assert res.metrics.fallback_triggered is True
    assert res.metrics.fallback_reason == "PROVIDER_EXECUTION_ERROR"
    # Primary slot MUST have been released before fallback started executing
    assert observed_active_during_fallback == [0]
    assert gw.active_slots == 0
    assert gw.queue_depth == 0


async def test_cancelled_queued_task_does_not_leak_queue_depth() -> None:
    primary = MockProvider("ollama", "gemma4:12b", latency_sec=0.15)
    gw = ConcurrencyQueueGateway(
        primary=primary,
        max_concurrent=1,
        max_queue_size=3,
        queue_timeout_ms=2000,
    )

    t1 = asyncio.create_task(gw.generate(_make_request("c-1")))
    await asyncio.sleep(0.02)
    t2 = asyncio.create_task(gw.generate(_make_request("c-2")))
    await asyncio.sleep(0.02)
    assert gw.active_slots == 1
    assert gw.queue_depth == 1

    t2.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t2

    assert gw.queue_depth == 0
    await t1
    assert gw.active_slots == 0
    assert gw.queue_depth == 0


async def test_ollama_provider_alias_tcp_probe_stream_and_tool_fallback() -> None:
    provider = OllamaProvider(base_url="http://127.0.0.1:1", model="gemma4")
    assert provider.default_model == "gemma4:12b"
    assert await provider.health_check(timeout_sec=0.2) is False

    # Verify positive TCP health_check against an ephemeral local server
    async def _noop(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(_noop, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        ok_provider = OllamaProvider(base_url=f"http://127.0.0.1:{port}", model="gemma4")
        assert await ok_provider.health_check(timeout_sec=0.5) is True

    # Streaming NDJSON response with native tool call & eval metrics
    class StreamBody(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield (
                json.dumps({"model": "gemma4:12b", "message": {"content": "Checking "}}) + "\n"
            ).encode()
            await asyncio.sleep(0.01)
            yield (
                json.dumps(
                    {
                        "model": "gemma4:12b",
                        "message": {
                            "content": "metrics.",
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "get_service_metrics",
                                        "arguments": {"service_id": "auth-api"},
                                    }
                                }
                            ],
                        },
                        "done": True,
                        "prompt_eval_count": 20,
                        "eval_count": 12,
                        "eval_duration": 200_000_000,
                    }
                )
                + "\n"
            ).encode()

    captured: dict[str, Any] = {}

    def _ollama_handler(req: httpx.Request) -> httpx.Response:
        captured["path"] = req.url.path
        captured["body"] = json.loads(req.content.decode())
        return httpx.Response(200, stream=StreamBody())

    stream_provider = OllamaProvider(
        base_url="http://mock-ollama:11434",
        model="gemma4",
        transport=httpx.MockTransport(_ollama_handler),
    )
    req = GatewayRequest(
        messages=[ChatMessage(role="user", content="check auth-api")],
        tools=[
            ToolDefinition(
                name="get_service_metrics",
                description="Read service metrics",
                parameters={"type": "object", "properties": {"service_id": {"type": "string"}}},
            )
        ],
        stream=True,
    )
    resp = await stream_provider.generate(req)
    assert captured["path"] == "/api/chat"
    assert captured["body"]["model"] == "gemma4:12b"
    assert captured["body"]["tools"][0]["function"]["name"] == "get_service_metrics"
    assert resp.content == "Checking metrics."
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "get_service_metrics"
    assert resp.tool_calls[0].arguments == {"service_id": "auth-api"}
    assert resp.metrics.ttft_ms > 0
    assert resp.metrics.tokens_per_sec == pytest.approx(60.0, rel=0.05)

    # JSON fallback tool-call parser ignores unknown tools and extracts allowed ones
    parsed = parse_fallback_tool_calls(
        '```json\n{"name": "get_service_metrics", "arguments": {"service_id": "sso-gateway"}}\n```',
        {"get_service_metrics"},
    )
    assert len(parsed) == 1 and parsed[0].arguments["service_id"] == "sso-gateway"
    assert (
        parse_fallback_tool_calls(
            '{"name": "drop_database", "arguments": {}}',
            {"get_service_metrics"},
        )
        == []
    )

    # ConnectError maps to MacHostUnreachableError
    def _fail_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    unreachable_provider = OllamaProvider(
        base_url="http://mock-ollama:11434",
        transport=httpx.MockTransport(_fail_handler),
    )
    with pytest.raises(MacHostUnreachableError):
        await unreachable_provider.generate(_make_request("unreachable-1"))


async def test_gemini_provider_missing_key_simulation_and_tool_calling() -> None:
    req = GatewayRequest(
        messages=[
            ChatMessage(role="system", content="You are an SRE triage agent."),
            ChatMessage(role="user", content="Investigate INC-101"),
            ChatMessage(
                role="assistant",
                content="",
                tool_calls=[
                    ToolCall(
                        id="c1",
                        name="get_service_metrics",
                        arguments={"service_id": "auth-api"},
                    )
                ],
            ),
            ChatMessage(
                role="tool",
                name="get_service_metrics",
                content=json.dumps({"error_rate_pct": 14.2}),
            ),
        ],
        tools=[
            ToolDefinition(
                name="get_service_metrics",
                description="Fetch service metrics",
                parameters={
                    "$schema": "https://json-schema.org/draft/2020-12/schema",
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"service_id": {"type": "string"}},
                },
            )
        ],
        stream=False,
    )

    # Missing key without simulation raises ProviderUnavailableError
    no_key = GeminiProvider(api_key=None, allow_simulation=False)
    with pytest.raises(ProviderUnavailableError):
        await no_key.generate(req)

    # Missing key with explicit simulation returns SIMULATED_OK
    sim = GeminiProvider(api_key=None, allow_simulation=True)
    sim_resp = await sim.generate(req)
    assert sim_resp.provider == "gemini"
    assert sim_resp.metrics.status == "SIMULATED_OK"

    # Configured key sends x-goog-api-key header, strips unsupported schema keys, parses functionCall
    captured: dict[str, Any] = {}

    def _gemini_handler(httpx_req: httpx.Request) -> httpx.Response:
        captured["key_header"] = httpx_req.headers.get("x-goog-api-key")
        captured["body"] = json.loads(httpx_req.content.decode())
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {"text": "Root cause likely DB pool exhaustion."},
                                {
                                    "functionCall": {
                                        "name": "get_recent_deployments",
                                        "args": {"service_id": "auth-api"},
                                    }
                                },
                            ]
                        },
                    }
                ],
                "usageMetadata": {"promptTokenCount": 42, "candidatesTokenCount": 18},
            },
        )

    configured = GeminiProvider(
        api_key="test-fake-key",
        model="gemini-2.5-flash",
        transport=httpx.MockTransport(_gemini_handler),
    )
    resp = await configured.generate(req)
    assert captured["key_header"] == "test-fake-key"
    assert "system_instruction" in captured["body"]
    fn_params = captured["body"]["tools"][0]["functionDeclarations"][0]["parameters"]
    assert "$schema" not in fn_params
    assert "additionalProperties" not in fn_params
    assert resp.content == "Root cause likely DB pool exhaustion."
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "get_recent_deployments"
    assert resp.metrics.prompt_tokens == 42
    assert resp.metrics.completion_tokens == 18


async def test_gateway_fastapi_endpoints_and_15_concurrent_load_test(tmp_path: Path) -> None:
    db_path = tmp_path / "api_runtime.sqlite"
    test_gw = ConcurrencyQueueGateway(
        primary=MockProvider("ollama", "gemma4:12b", healthy=True),
        fallback=MockProvider("gemini", "gemini-2.5-flash"),
        max_concurrent=3,
        max_queue_size=12,
        queue_timeout_ms=3000,
        db_path=db_path,
    )
    prev_gw = getattr(app.state, "gateway", None)
    app.state.gateway = test_gw
    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            st = await client.get("/api/gateway/status")
            assert st.status_code == 200
            st_json = st.json()
            assert st_json["max_concurrent"] == 3
            assert st_json["max_queue_size"] == 12
            assert st_json["active_slots"] == 0
            assert st_json["queue_depth"] == 0

            # Default 15 concurrent simulated load test
            lt = await client.post("/api/gateway/load-test", json={"concurrency": 15})
            assert lt.status_code == 200
            lt_json = lt.json()
            assert lt_json["concurrency"] == 15
            assert len(lt_json["results"]) == 15
            summary = lt_json["summary"]
            assert summary["total"] == 15
            assert summary["peak_active_slots"] <= 3
            assert summary["peak_queue_depth"] > 0
            assert summary["fallback_triggered"] > 0
            assert summary["errors"] == 0
            assert lt_json["gateway_status"]["active_slots"] == 0
            assert lt_json["gateway_status"]["queue_depth"] == 0

            # Verify logs persisted and readable via /api/gateway/logs
            logs_resp = await client.get("/api/gateway/logs?limit=20")
            assert logs_resp.status_code == 200
            logs_json = logs_resp.json()
            assert logs_json["count"] == 15
            assert any(row["fallback_triggered"] for row in logs_json["logs"])

            # Verify 429 QueueFull under tight max_queue_size
            lt_full = await client.post(
                "/api/gateway/load-test",
                json={"concurrency": 15, "max_concurrent": 2, "max_queue_size": 5},
            )
            assert lt_full.status_code == 200
            assert lt_full.json()["summary"]["rejected_429"] == 8  # 15 - (2 active + 5 queued)

            # Verify MAC_HOST_UNREACHABLE circuit-breaker fallback burst
            lt_down = await client.post(
                "/api/gateway/load-test",
                json={"concurrency": 5, "simulate_unreachable": True},
            )
            assert lt_down.status_code == 200
            down_summary = lt_down.json()["summary"]
            assert down_summary["fallback_triggered"] == 5
            assert down_summary["fallback_reasons"]["MAC_HOST_UNREACHABLE"] == 5

            # Verify Prometheus /metrics includes new gateway gauges & histograms
            mt = await client.get("/metrics")
            assert mt.status_code == 200
            assert "aporiax_triage_gateway_active_slots 0" in mt.text
            assert "aporiax_triage_gateway_queue_depth 0" in mt.text
            assert "aporiax_triage_gateway_rejected_total 8" in mt.text
            assert "aporiax_triage_gateway_request_duration_ms_bucket" in mt.text
            assert "aporiax_triage_gateway_queue_wait_ms_bucket" in mt.text
    finally:
        app.state.gateway = prev_gw


@pytest.mark.asyncio
async def test_circuit_breaker_cooldown_skips_probe_while_open_and_recovers_half_open(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "cb_cooldown.sqlite"
    primary = MockProvider(name="ollama", model="gemma4:12b", healthy=False, latency_sec=0.01)
    fallback = MockProvider(name="gemini", model="gemini-2.5-flash", healthy=True, latency_sec=0.01)
    gw = ConcurrencyQueueGateway(
        primary=primary,
        fallback=fallback,
        max_concurrent=2,
        max_queue_size=4,
        queue_timeout_ms=500,
        circuit_cooldown_sec=15.0,
        db_path=db_path,
    )

    req1 = GatewayRequest(messages=[ChatMessage(role="user", content="ping 1")])
    resp1 = await gw.generate(req1)
    assert resp1.provider == "gemini"
    assert resp1.metrics.fallback_triggered is True
    assert resp1.metrics.fallback_reason == "MAC_HOST_UNREACHABLE"
    assert gw.circuit_state == "OPEN"
    assert primary.health_check_count == 1

    # Second request during cooldown skips TCP probe entirely and goes straight to fallback
    req2 = GatewayRequest(messages=[ChatMessage(role="user", content="ping 2")])
    resp2 = await gw.generate(req2)
    assert resp2.provider == "gemini"
    assert resp2.metrics.fallback_triggered is True
    assert gw.circuit_state == "OPEN"
    assert primary.health_check_count == 1

    # Once cooldown expires and primary recovers, probe transitions OPEN -> HALF_OPEN -> CLOSED
    primary.healthy = True
    gw._circuit_open_until = time.monotonic() - 1.0
    resp3 = await gw.generate(GatewayRequest(messages=[ChatMessage(role="user", content="ping 3")]))
    assert resp3.provider == "ollama"
    assert resp3.metrics.fallback_triggered is False
    assert gw.circuit_state == "CLOSED"
    assert primary.health_check_count == 2


def test_gemini_thought_signature_preservation_and_skip_fallback() -> None:
    raw_response = {
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {
                    "parts": [
                        {"text": "Internal chain-of-thought reasoning", "thought": True},
                        {"text": "Checking service metrics now."},
                        {
                            "functionCall": {
                                "name": "get_service_metrics",
                                "args": {"service_id": "auth-api"},
                            },
                            "thoughtSignature": "sig-abc-123",
                        },
                        {
                            "functionCall": {
                                "name": "search_runbooks",
                                "args": {"query": "db pool"},
                            },
                            "thought_signature": "  sig-snake-456  ",
                        },
                    ]
                },
            }
        ]
    }
    texts, tool_calls, finish_reason = _parse_gemini_parts(raw_response)
    assert finish_reason == "stop"
    assert texts == ["Checking service metrics now."]
    assert len(tool_calls) == 2
    assert tool_calls[0].thought_signature == "sig-abc-123"
    assert tool_calls[1].thought_signature == "sig-snake-456"

    # Serialization echoes real thoughtSignature and emits skip sentinel when None
    req = GatewayRequest(
        messages=[
            ChatMessage(role="user", content="Investigate INC-101"),
            ChatMessage(
                role="assistant",
                content="",
                tool_calls=[
                    tool_calls[0],
                    ToolCall(
                        id="call-ollama-failover",
                        name="get_recent_deployments",
                        arguments={"service_id": "auth-api"},
                        thought_signature=None,
                    ),
                ],
            ),
            ChatMessage(
                role="tool",
                name="get_service_metrics",
                content=json.dumps({"error_rate_pct": 14.2}),
            ),
        ]
    )
    payload = _to_gemini_payload(req)
    model_parts = payload["contents"][1]["parts"]
    assert len(model_parts) == 2
    assert model_parts[0]["functionCall"]["name"] == "get_service_metrics"
    assert model_parts[0]["thoughtSignature"] == "sig-abc-123"
    assert model_parts[1]["functionCall"]["name"] == "get_recent_deployments"
    assert model_parts[1]["thoughtSignature"] == "skip_thought_signature_validator"


async def test_gemini_provider_retries_503_and_fails_over_to_secondary_model() -> None:
    req = GatewayRequest(
        messages=[ChatMessage(role="user", content="Investigate INC-101")],
        stream=False,
    )

    def _ok_payload(text: str) -> dict[str, Any]:
        return {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": text}]},
                }
            ],
            "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 8},
        }

    # Sub-case A: first call returns 503, second call returns 200 on same primary model
    calls_a: list[str] = []

    def _handler_a(httpx_req: httpx.Request) -> httpx.Response:
        calls_a.append(str(httpx_req.url))
        if len(calls_a) == 1:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(200, json=_ok_payload("Recovered on retry"))

    provider_a = GeminiProvider(
        api_key="test-fake-key",
        model="gemini-3.5-flash-lite",
        fallback_model="gemini-3.5-flash",
        retry_backoff_sec=0.0,
        transport=httpx.MockTransport(_handler_a),
    )
    resp_a = await provider_a.generate(req)
    assert len(calls_a) == 2
    assert all("gemini-3.5-flash-lite" in url for url in calls_a)
    assert resp_a.model == "gemini-3.5-flash-lite"
    assert resp_a.metrics.model == "gemini-3.5-flash-lite"
    assert resp_a.content == "Recovered on retry"

    # Sub-case B: first 2 calls on primary return 503 -> 3rd call switches to secondary model
    calls_b: list[str] = []

    def _handler_b(httpx_req: httpx.Request) -> httpx.Response:
        calls_b.append(str(httpx_req.url))
        if len(calls_b) <= 2:
            return httpx.Response(503, text="Still overloaded")
        return httpx.Response(200, json=_ok_payload("Succeeded on fallback model"))

    provider_b = GeminiProvider(
        api_key="test-fake-key",
        model="gemini-3.5-flash-lite",
        fallback_model="gemini-3.5-flash",
        retry_backoff_sec=0.0,
        transport=httpx.MockTransport(_handler_b),
    )
    resp_b = await provider_b.generate(req)
    assert len(calls_b) == 3
    assert "gemini-3.5-flash-lite" in calls_b[0]
    assert "gemini-3.5-flash-lite" in calls_b[1]
    assert "gemini-3.5-flash:" in calls_b[2]
    assert resp_b.model == "gemini-3.5-flash"
    assert resp_b.metrics.model == "gemini-3.5-flash"
    assert resp_b.content == "Succeeded on fallback model"

    # Sub-case C: first call returns 429 -> immediately switches to secondary model without primary retry
    calls_c: list[str] = []

    def _handler_c(httpx_req: httpx.Request) -> httpx.Response:
        calls_c.append(str(httpx_req.url))
        if len(calls_c) == 1:
            return httpx.Response(429, text="Quota exceeded")
        return httpx.Response(200, json=_ok_payload("Immediate 429 failover"))

    provider_c = GeminiProvider(
        api_key="test-fake-key",
        model="gemini-3.5-flash-lite",
        fallback_model="gemini-3.5-flash",
        retry_backoff_sec=5.0,
        transport=httpx.MockTransport(_handler_c),
    )
    t0 = time.perf_counter()
    resp_c = await provider_c.generate(req)
    elapsed = time.perf_counter() - t0
    assert len(calls_c) == 2
    assert "gemini-3.5-flash-lite:" in calls_c[0]
    assert "gemini-3.5-flash:" in calls_c[1]
    assert elapsed < 1.0  # did not sleep retry_backoff_sec on 429
    assert resp_c.model == "gemini-3.5-flash"
    assert resp_c.metrics.model == "gemini-3.5-flash"
    assert resp_c.content == "Immediate 429 failover"
