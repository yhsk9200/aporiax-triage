"""Standard provider interface, tool-calling schemas, metrics, and error types."""

from __future__ import annotations

import math
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def estimate_tokens(text: str) -> int:
    """Lightweight token estimate used when a provider omits usage counts."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


class GatewayError(Exception):
    """Base error raised by model gateway providers and queue controller."""

    code: str = "GATEWAY_ERROR"
    http_status: int = 500
    upstream_status: int | None = None

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        http_status: int | None = None,
        upstream_status: int | None = None,
    ):
        super().__init__(message)
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        self.upstream_status = upstream_status


class MacHostUnreachableError(GatewayError):
    """Raised when the local or Tailscale Ollama host fails TCP reachability check."""

    code = "MAC_HOST_UNREACHABLE"
    http_status = 503


class QueueFullError(GatewayError):
    """Raised when the in-memory request queue has reached max_queue_size."""

    code = "QUEUE_FULL"
    http_status = 429


class QueueTimeoutError(GatewayError):
    """Raised when a queued request exceeds queue_timeout_ms waiting for a slot."""

    code = "QUEUE_TIMEOUT"
    http_status = 504


class ProviderExecutionError(GatewayError):
    """Raised when a provider returns an HTTP/protocol/runtime error during inference."""

    code = "PROVIDER_EXECUTION_ERROR"
    http_status = 502


class ProviderUnavailableError(GatewayError):
    """Raised when a provider cannot be used (e.g., missing API key)."""

    code = "PROVIDER_UNAVAILABLE"
    http_status = 503


class ToolDefinition(BaseModel):
    """Standardized tool specification exposed to LLM providers."""

    name: str
    description: str
    parameters: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )


class ToolCall(BaseModel):
    """Normalized tool call returned by a model provider."""

    id: str = Field(default_factory=lambda: f"call-{uuid.uuid4().hex[:12]}")
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    thought_signature: str | None = None


class ChatMessage(BaseModel):
    """Normalized conversation message across Ollama and Gemini providers."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None


class GatewayRequest(BaseModel):
    """Standardized request payload accepted by ConcurrencyQueueGateway."""

    messages: list[ChatMessage]
    tools: list[ToolDefinition] = Field(default_factory=list)
    temperature: float = 0.0
    max_tokens: int = Field(default=1024, ge=1)
    model: str | None = None
    request_id: str = Field(default_factory=lambda: f"req-{uuid.uuid4().hex[:12]}")
    stream: bool = True
    metadata: dict[str, Any] = Field(default_factory=dict)


class GatewayMetrics(BaseModel):
    """Per-request observability record aligned with gateway_request_logs schema."""

    request_id: str
    provider: str
    model: str
    queue_wait_ms: float = 0.0
    ttft_ms: float = 0.0
    total_latency_ms: float = 0.0
    tokens_per_sec: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    tool_calls_count: int = 0
    fallback_triggered: bool = False
    fallback_reason: str | None = None
    status: str = "OK"
    created_at: str = Field(default_factory=utc_now_iso)


class GatewayResponse(BaseModel):
    """Standardized response returned by all providers and the queue gateway."""

    content: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    provider: str
    model: str
    metrics: GatewayMetrics
    finish_reason: str = "stop"
    raw: dict[str, Any] | None = None


class ModelProvider(ABC):
    """Abstract interface implemented by local Ollama, Gemini, and mock providers."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Short identifier for this provider (e.g., 'ollama', 'gemini')."""

    @property
    @abstractmethod
    def default_model(self) -> str:
        """Default model identifier used when request.model is omitted."""

    async def health_check(self, timeout_sec: float = 1.5) -> bool:
        """Fast reachability probe used by the gateway circuit breaker."""
        return True

    @abstractmethod
    async def generate(self, request: GatewayRequest) -> GatewayResponse:
        """Execute a chat / tool-calling inference request."""
