"""In-memory concurrency queue & circuit-breaker gateway (SPEC.md Section 5.2)."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.core.gateway.base import (
    GatewayError,
    GatewayMetrics,
    GatewayRequest,
    GatewayResponse,
    MacHostUnreachableError,
    ModelProvider,
    ProviderExecutionError,
    QueueFullError,
    QueueTimeoutError,
    utc_now_iso,
)

logger = logging.getLogger(__name__)

LATENCY_HISTOGRAM_BUCKETS_MS: tuple[float, ...] = (
    50.0,
    100.0,
    250.0,
    500.0,
    1000.0,
    2500.0,
    5000.0,
    10000.0,
)
QUEUE_WAIT_HISTOGRAM_BUCKETS_MS: tuple[float, ...] = (
    10.0,
    50.0,
    100.0,
    250.0,
    500.0,
    1000.0,
    3000.0,
    5000.0,
)

_ENSURE_LOGS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS gateway_request_logs (
    request_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    queue_wait_ms REAL NOT NULL,
    ttft_ms REAL NOT NULL,
    total_latency_ms REAL NOT NULL,
    tokens_per_sec REAL NOT NULL,
    tool_calls_count INTEGER NOT NULL,
    fallback_triggered INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""


class GatewayStatus(BaseModel):
    """Snapshot exposed via GET /api/gateway/status."""

    active_provider: str
    primary_provider: str
    primary_model: str
    fallback_provider: str | None = None
    fallback_model: str | None = None
    fallback_configured: bool = False
    circuit_state: Literal["CLOSED", "OPEN", "HALF_OPEN"] = "CLOSED"
    last_healthcheck_ok: bool | None = None
    last_healthcheck_at: str | None = None
    consecutive_failures: int = 0
    last_error: str | None = None
    max_concurrent: int
    active_slots: int
    available_slots: int
    peak_active_slots: int
    max_queue_size: int
    queue_depth: int
    peak_queue_depth: int
    queue_timeout_ms: int
    tcp_healthcheck_timeout_sec: float
    queue_full_policy: Literal["reject", "fallback"]
    total_requests: int = 0
    total_success: int = 0
    total_fallbacks: int = 0
    total_rejected_429: int = 0
    total_errors: int = 0
    fallback_reasons: dict[str, int] = Field(default_factory=dict)
    avg_queue_wait_ms: float = 0.0
    avg_ttft_ms: float = 0.0
    avg_total_latency_ms: float = 0.0
    avg_tokens_per_sec: float = 0.0


class _Histogram:
    """Thread-safe Prometheus-style cumulative histogram tracker."""

    def __init__(self, buckets: tuple[float, ...]) -> None:
        self.buckets = buckets
        self.bucket_counts = [0 for _ in buckets]
        self.count = 0
        self.total_sum = 0.0

    def observe(self, value: float) -> None:
        val = max(0.0, float(value))
        self.count += 1
        self.total_sum += val
        for idx, bound in enumerate(self.buckets):
            if val <= bound:
                self.bucket_counts[idx] += 1

    def render_prometheus(self, metric_name: str, help_text: str) -> list[str]:
        lines = [
            f"# HELP {metric_name} {help_text}",
            f"# TYPE {metric_name} histogram",
        ]
        for bound, count in zip(self.buckets, self.bucket_counts):
            le = int(bound) if bound.is_integer() else bound
            lines.append(f'{metric_name}_bucket{{le="{le}"}} {count}')
        lines.append(f'{metric_name}_bucket{{le="+Inf"}} {self.count}')
        lines.append(f"{metric_name}_sum {self.total_sum:.2f}")
        lines.append(f"{metric_name}_count {self.count}")
        return lines


class ConcurrencyQueueGateway:
    """Central in-memory concurrency controller with TCP circuit breaker and fallback.

    State machine (SPEC.md Section 5.2):
    1. TCP fast reachability probe (1.5s default). Failure -> MAC_HOST_UNREACHABLE -> immediate fallback.
    2. Semaphore slot check (max_concurrent). Free slot & empty queue -> immediate primary execution.
    3. Queue capacity check (max_queue_size). Full -> 429 QueueFull (or fallback by policy).
    4. Bounded in-memory queue wait (queue_timeout_ms). Timeout -> QUEUE_TIMEOUT -> fallback.
    5. Primary execution error/timeout -> release slot FIRST, then fallback.
    6. Every request (OK, fallback, 429, error) is persisted to SQLite gateway_request_logs
       and recorded in in-memory telemetry/histograms for /metrics.
    """

    def __init__(
        self,
        primary: ModelProvider,
        fallback: ModelProvider | None = None,
        *,
        max_concurrent: int = 3,
        max_queue_size: int = 12,
        queue_timeout_ms: int = 3000,
        tcp_healthcheck_timeout_sec: float = 1.5,
        queue_full_policy: Literal["reject", "fallback"] = "reject",
        circuit_cooldown_sec: float = 0.0,
        db_path: str | Path | None = None,
        recent_metrics_limit: int = 200,
    ) -> None:
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be >= 1")
        if max_queue_size < 0:
            raise ValueError("max_queue_size must be >= 0")
        if queue_timeout_ms < 1:
            raise ValueError("queue_timeout_ms must be >= 1")

        self.primary = primary
        self.fallback = fallback
        self.max_concurrent = max_concurrent
        self.max_queue_size = max_queue_size
        self.queue_timeout_ms = queue_timeout_ms
        self.tcp_healthcheck_timeout_sec = tcp_healthcheck_timeout_sec
        self.queue_full_policy = queue_full_policy
        self.circuit_cooldown_sec = max(0.0, circuit_cooldown_sec)
        self.db_path = Path(db_path) if db_path is not None else None

        # Concurrency primitives & leak-proof counters
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._active_slots: int = 0
        self._queue_depth: int = 0
        self._peak_active_slots: int = 0
        self._peak_queue_depth: int = 0

        # Circuit breaker state
        self._circuit_state: Literal["CLOSED", "OPEN", "HALF_OPEN"] = "CLOSED"
        self._circuit_open_until: float | None = None
        self._last_healthcheck_ok: bool | None = None
        self._last_healthcheck_at: str | None = None
        self._consecutive_failures: int = 0
        self._last_error: str | None = None

        # Telemetry & observability
        self._stats_lock = threading.Lock()
        self._db_lock = threading.Lock()
        self._total_requests: int = 0
        self._total_success: int = 0
        self._total_fallbacks: int = 0
        self._total_rejected_429: int = 0
        self._total_errors: int = 0
        self._fallback_reasons: dict[str, int] = {}
        self._recent_metrics: deque[GatewayMetrics] = deque(maxlen=recent_metrics_limit)
        self._latency_histogram = _Histogram(LATENCY_HISTOGRAM_BUCKETS_MS)
        self._queue_wait_histogram = _Histogram(QUEUE_WAIT_HISTOGRAM_BUCKETS_MS)

    @property
    def active_slots(self) -> int:
        return self._active_slots

    @property
    def queue_depth(self) -> int:
        return self._queue_depth

    @property
    def peak_active_slots(self) -> int:
        return self._peak_active_slots

    @property
    def peak_queue_depth(self) -> int:
        return self._peak_queue_depth

    @property
    def circuit_state(self) -> Literal["CLOSED", "OPEN", "HALF_OPEN"]:
        return self._circuit_state

    async def probe_primary(self) -> bool:
        """Run the fast TCP reachability probe and update circuit-breaker state."""
        now = time.monotonic()
        if (
            self.circuit_cooldown_sec > 0
            and self._circuit_state == "OPEN"
            and self._circuit_open_until is not None
            and now < self._circuit_open_until
        ):
            return False

        if self._circuit_state == "OPEN" and self.circuit_cooldown_sec > 0:
            self._circuit_state = "HALF_OPEN"

        try:
            reachable = await self.primary.health_check(
                timeout_sec=self.tcp_healthcheck_timeout_sec
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Primary health_check raised %s", exc)
            reachable = False

        self._last_healthcheck_ok = reachable
        self._last_healthcheck_at = utc_now_iso()

        if reachable:
            self._circuit_state = "CLOSED"
            self._circuit_open_until = None
            self._consecutive_failures = 0
            self._last_error = None
        else:
            self._circuit_state = "OPEN"
            self._consecutive_failures += 1
            self._last_error = "MAC_HOST_UNREACHABLE"
            if self.circuit_cooldown_sec > 0:
                self._circuit_open_until = now + self.circuit_cooldown_sec
            else:
                self._circuit_open_until = None
        return reachable

    async def generate(self, request: GatewayRequest) -> GatewayResponse:
        """Route a request through circuit breaker, semaphore queue, and fallback."""
        t_entry = time.perf_counter()

        # 1. Fast TCP reachability circuit breaker check
        if not await self.probe_primary():
            return await self._execute_fallback(
                request=request,
                reason="MAC_HOST_UNREACHABLE",
                queue_wait_ms=0.0,
                t_entry=t_entry,
                original_error=MacHostUnreachableError(
                    f"Primary provider '{self.primary.name}' failed TCP health check "
                    f"within {self.tcp_healthcheck_timeout_sec}s."
                ),
            )

        # 2. Semaphore acquisition & bounded in-memory request queue
        acquired_slot = False
        enqueued = False
        queue_wait_ms = 0.0
        t_queue_start = time.perf_counter()
        queue_outcome: Literal["acquired", "full", "timeout"] = "acquired"

        try:
            # Fast path when a slot is free and no earlier request is waiting (FIFO)
            if self._active_slots < self.max_concurrent and self._queue_depth == 0:
                self._active_slots += 1
                self._peak_active_slots = max(self._peak_active_slots, self._active_slots)
                try:
                    await self._semaphore.acquire()
                    acquired_slot = True
                except BaseException:
                    self._active_slots -= 1
                    raise
            elif self._queue_depth >= self.max_queue_size:
                queue_outcome = "full"
            else:
                self._queue_depth += 1
                self._peak_queue_depth = max(self._peak_queue_depth, self._queue_depth)
                enqueued = True
                try:
                    await asyncio.wait_for(
                        self._semaphore.acquire(),
                        timeout=self.queue_timeout_ms / 1000.0,
                    )
                except (asyncio.TimeoutError, TimeoutError):
                    queue_wait_ms = (time.perf_counter() - t_queue_start) * 1000.0
                    queue_outcome = "timeout"
                else:
                    # Atomically transition queued -> active (no await between mutations)
                    self._queue_depth -= 1
                    enqueued = False
                    self._active_slots += 1
                    self._peak_active_slots = max(
                        self._peak_active_slots, self._active_slots
                    )
                    acquired_slot = True
                    queue_wait_ms = (time.perf_counter() - t_queue_start) * 1000.0

            # 3. Execute primary while holding slot, then always release before any fallback
            if queue_outcome == "acquired":
                try:
                    primary_response = await self.primary.generate(request)
                except Exception as exc:  # noqa: BLE001
                    primary_error = exc
                    logger.warning(
                        "Primary provider '%s' failed for %s: %s",
                        self.primary.name,
                        request.request_id,
                        exc,
                    )
                    self._last_error = f"{type(exc).__name__}: {exc}"
                else:
                    primary_error = None
                    metrics = primary_response.metrics.model_copy(
                        update={
                            "request_id": request.request_id,
                            "queue_wait_ms": round(queue_wait_ms, 2),
                            "total_latency_ms": round(
                                (time.perf_counter() - t_entry) * 1000.0, 2
                            ),
                            "tool_calls_count": len(primary_response.tool_calls),
                            "fallback_triggered": False,
                            "fallback_reason": None,
                            "status": primary_response.metrics.status or "OK",
                        }
                    )
                    self.record_metrics(metrics)
                    return primary_response.model_copy(update={"metrics": metrics})
        finally:
            if enqueued:
                self._queue_depth -= 1
            if acquired_slot:
                self._active_slots -= 1
                self._semaphore.release()

        # Slot and queue counters are guaranteed released at this point!
        if queue_outcome == "full":
            err = QueueFullError(
                f"Gateway in-memory queue is full "
                f"({self.max_queue_size}/{self.max_queue_size}, "
                f"active_slots={self._active_slots}/{self.max_concurrent})."
            )
            if self.queue_full_policy == "fallback":
                return await self._execute_fallback(
                    request=request,
                    reason="QUEUE_FULL",
                    queue_wait_ms=0.0,
                    t_entry=t_entry,
                    original_error=err,
                )
            total_ms = (time.perf_counter() - t_entry) * 1000.0
            metrics = GatewayMetrics(
                request_id=request.request_id,
                provider=self.primary.name,
                model=request.model or self.primary.default_model,
                queue_wait_ms=0.0,
                ttft_ms=0.0,
                total_latency_ms=round(total_ms, 2),
                tokens_per_sec=0.0,
                tool_calls_count=0,
                fallback_triggered=False,
                fallback_reason="QUEUE_FULL",
                status="QUEUE_FULL",
            )
            self.record_metrics(metrics)
            raise err

        if queue_outcome == "timeout":
            return await self._execute_fallback(
                request=request,
                reason="QUEUE_TIMEOUT",
                queue_wait_ms=queue_wait_ms,
                t_entry=t_entry,
                original_error=QueueTimeoutError(
                    f"Request waited {queue_wait_ms:.1f}ms exceeding "
                    f"queue_timeout_ms={self.queue_timeout_ms}ms."
                ),
            )

        # Primary execution failed after acquiring slot; slot is already released.
        reason = (
            "MAC_HOST_UNREACHABLE"
            if isinstance(primary_error, MacHostUnreachableError)
            else "PROVIDER_EXECUTION_ERROR"
        )
        return await self._execute_fallback(
            request=request,
            reason=reason,
            queue_wait_ms=queue_wait_ms,
            t_entry=t_entry,
            original_error=primary_error
            if isinstance(primary_error, GatewayError)
            else ProviderExecutionError(str(primary_error)),
        )

    async def _execute_fallback(
        self,
        *,
        request: GatewayRequest,
        reason: str,
        queue_wait_ms: float,
        t_entry: float,
        original_error: GatewayError,
    ) -> GatewayResponse:
        if self.fallback is None:
            metrics = GatewayMetrics(
                request_id=request.request_id,
                provider=self.primary.name,
                model=request.model or self.primary.default_model,
                queue_wait_ms=round(queue_wait_ms, 2),
                ttft_ms=0.0,
                total_latency_ms=round((time.perf_counter() - t_entry) * 1000.0, 2),
                tokens_per_sec=0.0,
                tool_calls_count=0,
                fallback_triggered=False,
                fallback_reason=reason,
                status=reason,
            )
            self.record_metrics(metrics)
            raise original_error

        # Never force primary-specific model name (e.g. gemma4:12b) onto fallback provider
        fallback_request = request.model_copy(update={"model": None})
        try:
            fb_response = await self.fallback.generate(fallback_request)
        except Exception as fb_exc:  # noqa: BLE001
            self._last_error = f"Fallback failed after {reason}: {fb_exc}"
            metrics = GatewayMetrics(
                request_id=request.request_id,
                provider=self.fallback.name,
                model=self.fallback.default_model,
                queue_wait_ms=round(queue_wait_ms, 2),
                ttft_ms=0.0,
                total_latency_ms=round((time.perf_counter() - t_entry) * 1000.0, 2),
                tokens_per_sec=0.0,
                tool_calls_count=0,
                fallback_triggered=True,
                fallback_reason=reason,
                status="FALLBACK_FAILED",
            )
            self.record_metrics(metrics)
            raise

        fb_status = (
            "FALLBACK_SIMULATED"
            if fb_response.metrics.status == "SIMULATED_OK"
            else "FALLBACK_OK"
        )
        metrics = fb_response.metrics.model_copy(
            update={
                "request_id": request.request_id,
                "queue_wait_ms": round(queue_wait_ms, 2),
                "total_latency_ms": round((time.perf_counter() - t_entry) * 1000.0, 2),
                "tool_calls_count": len(fb_response.tool_calls),
                "fallback_triggered": True,
                "fallback_reason": reason,
                "status": fb_status,
            }
        )
        self.record_metrics(metrics)
        return fb_response.model_copy(update={"metrics": metrics})

    def record_metrics(self, metrics: GatewayMetrics, *, persist: bool = True) -> None:
        """Record request telemetry in memory and persist to SQLite gateway_request_logs."""
        with self._stats_lock:
            self._total_requests += 1
            if metrics.status == "QUEUE_FULL":
                self._total_rejected_429 += 1
            elif metrics.status in {"FALLBACK_FAILED"} or (
                not metrics.fallback_triggered and metrics.status not in {"OK", "SIMULATED_OK"}
            ):
                self._total_errors += 1
            else:
                self._total_success += 1

            if metrics.fallback_triggered:
                self._total_fallbacks += 1
                if metrics.fallback_reason:
                    self._fallback_reasons[metrics.fallback_reason] = (
                        self._fallback_reasons.get(metrics.fallback_reason, 0) + 1
                    )
            elif metrics.status == "QUEUE_FULL":
                self._fallback_reasons["QUEUE_FULL"] = (
                    self._fallback_reasons.get("QUEUE_FULL", 0) + 1
                )

            self._recent_metrics.append(metrics)
            self._latency_histogram.observe(metrics.total_latency_ms)
            self._queue_wait_histogram.observe(metrics.queue_wait_ms)

        if persist and self.db_path is not None:
            self._persist_log_sync(metrics)

    def merge_burst_telemetry(
        self,
        *,
        peak_active_slots: int,
        peak_queue_depth: int,
        metrics_list: list[GatewayMetrics],
    ) -> None:
        """Mirror simulated load-test metrics into this gateway's telemetry view."""
        self._peak_active_slots = max(self._peak_active_slots, peak_active_slots)
        self._peak_queue_depth = max(self._peak_queue_depth, peak_queue_depth)
        for item in metrics_list:
            # Already persisted by the burst gateway to shared db_path
            self.record_metrics(item, persist=False)

    def _persist_log_sync(self, metrics: GatewayMetrics) -> None:
        assert self.db_path is not None
        with self._db_lock:
            try:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(self.db_path, timeout=5.0)
                try:
                    conn.execute("PRAGMA busy_timeout = 5000")
                    conn.execute(_ENSURE_LOGS_TABLE_SQL)
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO gateway_request_logs (
                            request_id, provider, model, queue_wait_ms, ttft_ms,
                            total_latency_ms, tokens_per_sec, tool_calls_count,
                            fallback_triggered, status, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            metrics.request_id,
                            metrics.provider,
                            metrics.model,
                            float(metrics.queue_wait_ms),
                            float(metrics.ttft_ms),
                            float(metrics.total_latency_ms),
                            float(metrics.tokens_per_sec),
                            int(metrics.tool_calls_count),
                            1 if metrics.fallback_triggered else 0,
                            metrics.status,
                            metrics.created_at,
                        ),
                    )
                    conn.commit()
                finally:
                    conn.close()
            except sqlite3.Error as exc:
                logger.warning("Failed to persist gateway_request_logs row: %s", exc)

    def get_recent_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return most recent gateway_request_logs rows from SQLite or memory."""
        clamped = max(1, min(limit, 200))
        if self.db_path is not None and self.db_path.exists():
            try:
                conn = sqlite3.connect(self.db_path, timeout=5.0)
                conn.row_factory = sqlite3.Row
                try:
                    rows = conn.execute(
                        """
                        SELECT request_id, provider, model, queue_wait_ms, ttft_ms,
                               total_latency_ms, tokens_per_sec, tool_calls_count,
                               fallback_triggered, status, created_at
                        FROM gateway_request_logs
                        ORDER BY created_at DESC, rowid DESC
                        LIMIT ?
                        """,
                        (clamped,),
                    ).fetchall()
                    return [
                        {
                            "request_id": row["request_id"],
                            "provider": row["provider"],
                            "model": row["model"],
                            "queue_wait_ms": row["queue_wait_ms"],
                            "ttft_ms": row["ttft_ms"],
                            "total_latency_ms": row["total_latency_ms"],
                            "tokens_per_sec": row["tokens_per_sec"],
                            "tool_calls_count": row["tool_calls_count"],
                            "fallback_triggered": bool(row["fallback_triggered"]),
                            "status": row["status"],
                            "created_at": row["created_at"],
                        }
                        for row in rows
                    ]
                finally:
                    conn.close()
            except sqlite3.Error as exc:
                logger.debug("Falling back to in-memory gateway logs: %s", exc)

        with self._stats_lock:
            items = list(reversed(self._recent_metrics))[:clamped]
        return [item.model_dump() for item in items]

    def get_status(self) -> GatewayStatus:
        """Return current gateway configuration, circuit state, slot usage, and averages."""
        with self._stats_lock:
            recent = list(self._recent_metrics)
            total_requests = self._total_requests
            total_success = self._total_success
            total_fallbacks = self._total_fallbacks
            total_rejected_429 = self._total_rejected_429
            total_errors = self._total_errors
            fallback_reasons = dict(self._fallback_reasons)

        def _avg(values: list[float]) -> float:
            return round(sum(values) / len(values), 2) if values else 0.0

        active_provider = (
            self.fallback.name
            if self._circuit_state == "OPEN" and self.fallback is not None
            else self.primary.name
        )
        fallback_configured = bool(
            self.fallback is not None
            and (
                getattr(self.fallback, "is_configured", True)
                or getattr(self.fallback, "allow_simulation", False)
            )
        )
        return GatewayStatus(
            active_provider=active_provider,
            primary_provider=self.primary.name,
            primary_model=self.primary.default_model,
            fallback_provider=self.fallback.name if self.fallback else None,
            fallback_model=self.fallback.default_model if self.fallback else None,
            fallback_configured=fallback_configured,
            circuit_state=self._circuit_state,
            last_healthcheck_ok=self._last_healthcheck_ok,
            last_healthcheck_at=self._last_healthcheck_at,
            consecutive_failures=self._consecutive_failures,
            last_error=self._last_error,
            max_concurrent=self.max_concurrent,
            active_slots=self._active_slots,
            available_slots=max(0, self.max_concurrent - self._active_slots),
            peak_active_slots=self._peak_active_slots,
            max_queue_size=self.max_queue_size,
            queue_depth=self._queue_depth,
            peak_queue_depth=self._peak_queue_depth,
            queue_timeout_ms=self.queue_timeout_ms,
            tcp_healthcheck_timeout_sec=self.tcp_healthcheck_timeout_sec,
            queue_full_policy=self.queue_full_policy,
            total_requests=total_requests,
            total_success=total_success,
            total_fallbacks=total_fallbacks,
            total_rejected_429=total_rejected_429,
            total_errors=total_errors,
            fallback_reasons=fallback_reasons,
            avg_queue_wait_ms=_avg([m.queue_wait_ms for m in recent]),
            avg_ttft_ms=_avg([m.ttft_ms for m in recent if m.ttft_ms > 0]),
            avg_total_latency_ms=_avg([m.total_latency_ms for m in recent]),
            avg_tokens_per_sec=_avg(
                [m.tokens_per_sec for m in recent if m.tokens_per_sec > 0]
            ),
        )

    def get_prometheus_metrics(self) -> list[str]:
        """Render gateway gauges, counters, and latency histograms in Prometheus format."""
        circuit_val = 0 if self._circuit_state == "CLOSED" else 1 if self._circuit_state == "HALF_OPEN" else 2
        with self._stats_lock:
            rejected = self._total_rejected_429
            errors = self._total_errors
            lines = [
                "# HELP aporiax_triage_gateway_active_slots Active primary inference semaphore slots.",
                "# TYPE aporiax_triage_gateway_active_slots gauge",
                f"aporiax_triage_gateway_active_slots {self._active_slots}",
                "# HELP aporiax_triage_gateway_max_concurrent Configured maximum concurrent primary slots.",
                "# TYPE aporiax_triage_gateway_max_concurrent gauge",
                f"aporiax_triage_gateway_max_concurrent {self.max_concurrent}",
                "# HELP aporiax_triage_gateway_queue_depth Current in-memory queue depth.",
                "# TYPE aporiax_triage_gateway_queue_depth gauge",
                f"aporiax_triage_gateway_queue_depth {self._queue_depth}",
                "# HELP aporiax_triage_gateway_max_queue_size Configured maximum in-memory queue size.",
                "# TYPE aporiax_triage_gateway_max_queue_size gauge",
                f"aporiax_triage_gateway_max_queue_size {self.max_queue_size}",
                "# HELP aporiax_triage_gateway_circuit_state Circuit breaker state (0=CLOSED, 1=HALF_OPEN, 2=OPEN).",
                "# TYPE aporiax_triage_gateway_circuit_state gauge",
                f"aporiax_triage_gateway_circuit_state {circuit_val}",
                "# HELP aporiax_triage_gateway_rejected_total Total 429 QueueFull rejections.",
                "# TYPE aporiax_triage_gateway_rejected_total counter",
                f"aporiax_triage_gateway_rejected_total {rejected}",
                "# HELP aporiax_triage_gateway_errors_total Total gateway errors.",
                "# TYPE aporiax_triage_gateway_errors_total counter",
                f"aporiax_triage_gateway_errors_total {errors}",
            ]
            lines.extend(
                self._latency_histogram.render_prometheus(
                    "aporiax_triage_gateway_request_duration_ms",
                    "End-to-end LLM gateway request latency in milliseconds.",
                )
            )
            lines.extend(
                self._queue_wait_histogram.render_prometheus(
                    "aporiax_triage_gateway_queue_wait_ms",
                    "Time spent waiting in the in-memory request queue in milliseconds.",
                )
            )
        return lines
