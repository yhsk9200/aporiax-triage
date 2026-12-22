"""Reusable Model Gateway package for hybrid serving and concurrency control."""

from backend.core.gateway.base import (
    ChatMessage,
    GatewayError,
    GatewayMetrics,
    GatewayRequest,
    GatewayResponse,
    MacHostUnreachableError,
    ModelProvider,
    ProviderExecutionError,
    ProviderUnavailableError,
    QueueFullError,
    QueueTimeoutError,
    ToolCall,
    ToolDefinition,
    estimate_tokens,
    utc_now_iso,
)
from backend.core.gateway.gemini_provider import GeminiProvider
from backend.core.gateway.ollama_provider import OllamaProvider
from backend.core.gateway.queue_gateway import ConcurrencyQueueGateway, GatewayStatus

__all__ = [
    "ChatMessage",
    "ConcurrencyQueueGateway",
    "GatewayError",
    "GatewayMetrics",
    "GatewayRequest",
    "GatewayResponse",
    "GatewayStatus",
    "GeminiProvider",
    "MacHostUnreachableError",
    "ModelProvider",
    "OllamaProvider",
    "ProviderExecutionError",
    "ProviderUnavailableError",
    "QueueFullError",
    "QueueTimeoutError",
    "ToolCall",
    "ToolDefinition",
    "estimate_tokens",
    "utc_now_iso",
]
