"""FastAPI router for Model Gateway status, request logs, and burst load testing."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.core.gateway.base import (
    ChatMessage,
    GatewayError,
    GatewayMetrics,
    GatewayRequest,
    GatewayResponse,
    ModelProvider,
    QueueFullError,
    estimate_tokens,
)
from backend.core.gateway.gemini_provider import GeminiProvider
from backend.core.gateway.ollama_provider import OllamaProvider
from backend.core.gateway.queue_gateway import ConcurrencyQueueGateway, GatewayStatus

router = APIRouter(prefix="/api/gateway", tags=["gateway"])


def create_default_gateway() -> ConcurrencyQueueGateway:
    """Build the default runtime ConcurrencyQueueGateway from application settings."""
    settings = get_settings()
    primary = OllamaProvider(
        base_url=settings.ollama_base_url,
        model=settings.ollama_model,
        healthcheck_timeout_sec=settings.tcp_healthcheck_timeout_sec,
    )
    fallback = GeminiProvider(
        api_key=settings.gemini_api_key,
        model=settings.gemini_model,
        fallback_model=settings.gemini_fallback_model,
    )
    return ConcurrencyQueueGateway(
        primary=primary,
        fallback=fallback,
        max_concurrent=settings.max_concurrent,
        max_queue_size=settings.max_queue_size,
        queue_timeout_ms=settings.queue_timeout_ms,
        tcp_healthcheck_timeout_sec=settings.tcp_healthcheck_timeout_sec,
        circuit_cooldown_sec=settings.circuit_cooldown_sec,
        queue_full_policy="reject",
        db_path=settings.runtime_db_path,
    )


def get_gateway(request: Request) -> ConcurrencyQueueGateway:
    """Retrieve the active ConcurrencyQueueGateway from FastAPI app state."""
    gateway = getattr(request.app.state, "gateway", None)
    if gateway is None:
        gateway = create_default_gateway()
        request.app.state.gateway = gateway
    return gateway


class GatewayLogsResponse(BaseModel):
    logs: list[dict[str, Any]]
    count: int


class LoadTestRequest(BaseModel):
    """Parameters for POST /api/gateway/load-test (defaults to 15 concurrent simulated requests)."""

    concurrency: int = Field(default=15, ge=1, le=50)
    mode: Literal["simulate", "live"] = "simulate"
    max_concurrent: int | None = Field(default=None, ge=1, le=20)
    max_queue_size: int | None = Field(default=None, ge=0, le=100)
    queue_timeout_ms: int | None = Field(default=None, ge=10, le=30000)
    queue_full_policy: Literal["reject", "fallback"] = "reject"
    simulate_unreachable: bool = False
    simulated_primary_latency_ms: float = Field(default=220.0, ge=5.0, le=5000.0)
    simulated_fallback_latency_ms: float = Field(default=60.0, ge=5.0, le=5000.0)


class LoadTestItemResult(BaseModel):
    index: int
    request_id: str
    provider: str
    model: str
    status: str
    http_status: int
    queue_wait_ms: float
    ttft_ms: float
    total_latency_ms: float
    tokens_per_sec: float
    fallback_triggered: bool
    fallback_reason: str | None = None
    error: str | None = None


class LoadTestResponse(BaseModel):
    mode: Literal["simulate", "live"]
    concurrency: int
    config: dict[str, Any]
    elapsed_ms: float
    summary: dict[str, Any]
    results: list[LoadTestItemResult]
    gateway_status: GatewayStatus


class _SimulatedProvider(ModelProvider):
    """Deterministic async mock provider used solely for safe demo load testing."""

    def __init__(
        self,
        *,
        provider_name: str,
        model_name: str,
        latency_ms: float,
        ttft_ratio: float,
        tokens_per_sec: float,
        reachable: bool = True,
        simulated_status: str = "SIMULATED_OK",
    ) -> None:
        self._name = provider_name
        self._model = model_name
        self._latency_ms = latency_ms
        self._ttft_ratio = ttft_ratio
        self._tokens_per_sec = tokens_per_sec
        self._reachable = reachable
        self._simulated_status = simulated_status

    @property
    def name(self) -> str:
        return self._name

    @property
    def default_model(self) -> str:
        return self._model

    async def health_check(self, timeout_sec: float = 1.5) -> bool:
        await asyncio.sleep(0.002)
        return self._reachable

    async def generate(self, request: GatewayRequest) -> GatewayResponse:
        t0 = time.perf_counter()
        ttft_delay_sec = (self._latency_ms * self._ttft_ratio) / 1000.0
        tail_delay_sec = (self._latency_ms * (1.0 - self._ttft_ratio)) / 1000.0
        await asyncio.sleep(ttft_delay_sec)
        ttft_ms = (time.perf_counter() - t0) * 1000.0
        await asyncio.sleep(tail_delay_sec)
        total_ms = (time.perf_counter() - t0) * 1000.0

        content = f"[{self._name}:{self._model}] Simulated triage analysis complete."
        completion_tokens = estimate_tokens(content)
        metrics = GatewayMetrics(
            request_id=request.request_id,
            provider=self._name,
            model=self._model,
            ttft_ms=round(ttft_ms, 2),
            total_latency_ms=round(total_ms, 2),
            tokens_per_sec=self._tokens_per_sec,
            prompt_tokens=sum(estimate_tokens(m.content) for m in request.messages),
            completion_tokens=completion_tokens,
            tool_calls_count=0,
            status=self._simulated_status,
        )
        return GatewayResponse(
            content=content,
            tool_calls=[],
            provider=self._name,
            model=self._model,
            metrics=metrics,
            raw={"simulated": True},
        )


@router.get("/status", response_model=GatewayStatus)
async def gateway_status(
    probe: bool = Query(default=False, description="Run live TCP probe before returning status."),
    gateway: ConcurrencyQueueGateway = Depends(get_gateway),
) -> GatewayStatus:
    """Return active provider, circuit-breaker state, semaphore slots, queue depth, and averages."""
    if probe:
        await gateway.probe_primary()
    return gateway.get_status()


@router.get("/logs", response_model=GatewayLogsResponse)
async def gateway_logs(
    limit: int = Query(default=50, ge=1, le=200),
    gateway: ConcurrencyQueueGateway = Depends(get_gateway),
) -> GatewayLogsResponse:
    """Return recent rows from SQLite gateway_request_logs."""
    logs = gateway.get_recent_logs(limit=limit)
    return GatewayLogsResponse(logs=logs, count=len(logs))


@router.post("/load-test", response_model=LoadTestResponse)
async def gateway_load_test(
    payload: LoadTestRequest,
    gateway: ConcurrencyQueueGateway = Depends(get_gateway),
) -> LoadTestResponse:
    """Dispatch concurrent requests (default 15) to demonstrate queuing, fallback, and 429 behavior."""
    if payload.mode == "live" and not get_settings().allow_live_load_test:
        raise HTTPException(
            status_code=403,
            detail="공개 데모 환경에서는 live 부하 테스트가 비활성화되어 있습니다. simulate 모드를 사용해 주세요.",
        )

    run_id = uuid.uuid4().hex[:6]
    max_concurrent = payload.max_concurrent or gateway.max_concurrent
    max_queue_size = (
        payload.max_queue_size if payload.max_queue_size is not None else gateway.max_queue_size
    )

    if payload.mode == "simulate":
        queue_timeout_ms = payload.queue_timeout_ms or min(gateway.queue_timeout_ms, 350)
        sim_primary = _SimulatedProvider(
            provider_name=gateway.primary.name,
            model_name=gateway.primary.default_model,
            latency_ms=payload.simulated_primary_latency_ms,
            ttft_ratio=0.35,
            tokens_per_sec=46.5,
            reachable=not payload.simulate_unreachable,
            simulated_status="SIMULATED_OK",
        )
        fallback_model = (
            gateway.fallback.default_model if gateway.fallback else "gemini-2.5-flash"
        )
        sim_fallback = _SimulatedProvider(
            provider_name=gateway.fallback.name if gateway.fallback else "gemini",
            model_name=f"{fallback_model}-simulated",
            latency_ms=payload.simulated_fallback_latency_ms,
            ttft_ratio=0.3,
            tokens_per_sec=112.0,
            reachable=True,
            simulated_status="SIMULATED_OK",
        )
        target_gateway = ConcurrencyQueueGateway(
            primary=sim_primary,
            fallback=sim_fallback,
            max_concurrent=max_concurrent,
            max_queue_size=max_queue_size,
            queue_timeout_ms=queue_timeout_ms,
            tcp_healthcheck_timeout_sec=gateway.tcp_healthcheck_timeout_sec,
            queue_full_policy=payload.queue_full_policy,
            db_path=gateway.db_path,
        )
        is_isolated_sim = True
    else:
        queue_timeout_ms = gateway.queue_timeout_ms
        target_gateway = gateway
        is_isolated_sim = False

    async def _run_one(idx: int) -> LoadTestItemResult:
        req = GatewayRequest(
            request_id=f"lt-{run_id}-{idx:02d}",
            messages=[
                ChatMessage(
                    role="user",
                    content=f"Load test probe #{idx}: summarize active latency spike.",
                )
            ],
            max_tokens=128,
            stream=True,
        )
        t_start = time.perf_counter()
        try:
            resp = await target_gateway.generate(req)
            m = resp.metrics
            return LoadTestItemResult(
                index=idx,
                request_id=req.request_id,
                provider=resp.provider,
                model=resp.model,
                status=m.status,
                http_status=200,
                queue_wait_ms=m.queue_wait_ms,
                ttft_ms=m.ttft_ms,
                total_latency_ms=m.total_latency_ms,
                tokens_per_sec=m.tokens_per_sec,
                fallback_triggered=m.fallback_triggered,
                fallback_reason=m.fallback_reason,
            )
        except QueueFullError as exc:
            return LoadTestItemResult(
                index=idx,
                request_id=req.request_id,
                provider=target_gateway.primary.name,
                model=target_gateway.primary.default_model,
                status="QUEUE_FULL",
                http_status=429,
                queue_wait_ms=0.0,
                ttft_ms=0.0,
                total_latency_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
                tokens_per_sec=0.0,
                fallback_triggered=False,
                fallback_reason="QUEUE_FULL",
                error=str(exc),
            )
        except GatewayError as exc:
            return LoadTestItemResult(
                index=idx,
                request_id=req.request_id,
                provider=target_gateway.primary.name,
                model=target_gateway.primary.default_model,
                status=exc.code,
                http_status=exc.http_status,
                queue_wait_ms=0.0,
                ttft_ms=0.0,
                total_latency_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
                tokens_per_sec=0.0,
                fallback_triggered=False,
                fallback_reason=exc.code,
                error=str(exc),
            )
        except Exception as exc:  # noqa: BLE001
            return LoadTestItemResult(
                index=idx,
                request_id=req.request_id,
                provider=target_gateway.primary.name,
                model=target_gateway.primary.default_model,
                status="ERROR",
                http_status=503,
                queue_wait_ms=0.0,
                ttft_ms=0.0,
                total_latency_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
                tokens_per_sec=0.0,
                fallback_triggered=False,
                error=str(exc),
            )

    t_burst = time.perf_counter()
    results = await asyncio.gather(*[_run_one(i) for i in range(1, payload.concurrency + 1)])
    elapsed_ms = round((time.perf_counter() - t_burst) * 1000.0, 2)

    burst_status = target_gateway.get_status()
    if is_isolated_sim:
        # Mirror burst metrics to the app gateway so /api/gateway/status & /metrics reflect them
        collected_metrics = list(target_gateway._recent_metrics)
        gateway.merge_burst_telemetry(
            peak_active_slots=burst_status.peak_active_slots,
            peak_queue_depth=burst_status.peak_queue_depth,
            metrics_list=collected_metrics,
        )

    succeeded_primary = sum(
        1 for r in results if not r.fallback_triggered and r.http_status == 200
    )
    fallback_count = sum(1 for r in results if r.fallback_triggered)
    rejected_429 = sum(1 for r in results if r.http_status == 429)
    errors = sum(1 for r in results if r.http_status not in (200, 429))

    ttfts = [r.ttft_ms for r in results if r.ttft_ms > 0]
    tps_vals = [r.tokens_per_sec for r in results if r.tokens_per_sec > 0]
    summary = {
        "total": len(results),
        "succeeded_primary": succeeded_primary,
        "fallback_triggered": fallback_count,
        "rejected_429": rejected_429,
        "errors": errors,
        "peak_active_slots": burst_status.peak_active_slots,
        "peak_queue_depth": burst_status.peak_queue_depth,
        "avg_queue_wait_ms": round(
            sum(r.queue_wait_ms for r in results) / len(results), 2
        )
        if results
        else 0.0,
        "avg_ttft_ms": round(sum(ttfts) / len(ttfts), 2) if ttfts else 0.0,
        "avg_tokens_per_sec": round(sum(tps_vals) / len(tps_vals), 2) if tps_vals else 0.0,
        "fallback_reasons": burst_status.fallback_reasons,
    }

    return LoadTestResponse(
        mode=payload.mode,
        concurrency=payload.concurrency,
        config={
            "max_concurrent": target_gateway.max_concurrent,
            "max_queue_size": target_gateway.max_queue_size,
            "queue_timeout_ms": target_gateway.queue_timeout_ms,
            "queue_full_policy": target_gateway.queue_full_policy,
            "simulate_unreachable": payload.simulate_unreachable,
        },
        elapsed_ms=elapsed_ms,
        summary=summary,
        results=list(results),
        gateway_status=gateway.get_status(),
    )
