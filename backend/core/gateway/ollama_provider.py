"""Local / Tailscale Mac Ollama provider adapter with TCP 1.5s probe and TTFT metrics."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.core.gateway.base import (
    ChatMessage,
    GatewayMetrics,
    GatewayRequest,
    GatewayResponse,
    MacHostUnreachableError,
    ModelProvider,
    ProviderExecutionError,
    ToolCall,
    ToolDefinition,
    estimate_tokens,
)

logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_MODEL_ALIASES: dict[str, str] = {
    "gemma4": "gemma4:12b",
    "gemma4:latest": "gemma4:12b",
}

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL | re.IGNORECASE)


def _extract_host_port(base_url: str) -> tuple[str, int]:
    """Extract hostname and TCP port from an HTTP(S) Ollama base URL."""
    parsed = urlsplit(base_url)
    host = parsed.hostname
    if not host:
        raise ValueError(f"Invalid Ollama base_url (missing host): {base_url!r}")
    if parsed.port is not None:
        return host, parsed.port
    return host, 443 if parsed.scheme == "https" else 80


def _to_ollama_messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for msg in messages:
        entry: dict[str, Any] = {"role": msg.role, "content": msg.content}
        if msg.role == "assistant" and msg.tool_calls:
            entry["tool_calls"] = [
                {
                    "function": {
                        "name": tc.name,
                        "arguments": tc.arguments,
                    }
                }
                for tc in msg.tool_calls
            ]
        if msg.role == "tool" and msg.name:
            entry["tool_name"] = msg.name
        converted.append(entry)
    return converted


def _to_ollama_tools(tools: list[ToolDefinition]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        }
        for tool in tools
    ]


def _normalize_arguments(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {"raw": raw_args}
    return {}


def _parse_native_tool_calls(raw_tool_calls: Any) -> list[ToolCall]:
    parsed: list[ToolCall] = []
    if not isinstance(raw_tool_calls, list):
        return parsed
    for item in raw_tool_calls:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else item
        name = fn.get("name")
        if not name or not isinstance(name, str):
            continue
        args = _normalize_arguments(fn.get("arguments", fn.get("args", {})))
        call_id = item.get("id")
        if isinstance(call_id, str) and call_id:
            parsed.append(ToolCall(id=call_id, name=name, arguments=args))
        else:
            parsed.append(ToolCall(name=name, arguments=args))
    return parsed


def _coerce_tool_call_candidate(obj: Any, allowed_names: set[str]) -> list[ToolCall]:
    results: list[ToolCall] = []
    if isinstance(obj, list):
        for item in obj:
            results.extend(_coerce_tool_call_candidate(item, allowed_names))
        return results
    if not isinstance(obj, dict):
        return results

    if "tool_calls" in obj and isinstance(obj["tool_calls"], list):
        return _coerce_tool_call_candidate(obj["tool_calls"], allowed_names)

    # Support {"function": {"name": ..., "arguments": ...}}
    if "function" in obj and isinstance(obj["function"], dict):
        obj = obj["function"]

    name = obj.get("name") or obj.get("tool")
    if isinstance(name, str) and name in allowed_names:
        raw_args = obj.get("arguments", obj.get("args", obj.get("parameters", {})))
        results.append(ToolCall(name=name, arguments=_normalize_arguments(raw_args)))
    return results


def parse_fallback_tool_calls(content: str, allowed_tool_names: set[str]) -> list[ToolCall]:
    """Parse JSON tool-call payloads emitted inside plain text when native tool_calls is empty."""
    if not content or not allowed_tool_names:
        return []

    candidates: list[str] = []
    for match in _JSON_BLOCK_RE.finditer(content):
        candidates.append(match.group(1))

    stripped = content.strip()
    if stripped.startswith(("{", "[")):
        candidates.append(stripped)

    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        calls = _coerce_tool_call_candidate(payload, allowed_tool_names)
        if calls:
            return calls
    return []


class OllamaProvider(ModelProvider):
    """Adapter for local or Tailscale-connected Mac Ollama (Metal GPU)."""

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "gemma4:12b",
        *,
        timeout_sec: float = 60.0,
        healthcheck_timeout_sec: float = 1.5,
        think: bool | None = False,
        model_aliases: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_aliases = (
            dict(model_aliases) if model_aliases is not None else dict(DEFAULT_OLLAMA_MODEL_ALIASES)
        )
        self._default_model = self._resolve_model(model)
        self.timeout_sec = timeout_sec
        self.healthcheck_timeout_sec = healthcheck_timeout_sec
        self.think = think
        self._transport = transport

    @property
    def name(self) -> str:
        return "ollama"

    @property
    def default_model(self) -> str:
        return self._default_model

    def _resolve_model(self, model_name: str) -> str:
        cleaned = model_name.strip()
        return self.model_aliases.get(cleaned, cleaned)

    async def health_check(self, timeout_sec: float | None = None) -> bool:
        """Perform a fast TCP connect check using asyncio.open_connection."""
        effective_timeout = (
            self.healthcheck_timeout_sec if timeout_sec is None else timeout_sec
        )
        try:
            host, port = _extract_host_port(self.base_url)
        except ValueError as exc:
            logger.warning("Invalid Ollama base URL during health check: %s", exc)
            return False

        writer: asyncio.StreamWriter | None = None
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port),
                timeout=effective_timeout,
            )
            return True
        except (OSError, TimeoutError, asyncio.TimeoutError) as exc:
            logger.debug(
                "Ollama TCP health check failed for %s:%s within %.2fs (%s)",
                host,
                port,
                effective_timeout,
                exc,
            )
            return False
        finally:
            if writer is not None:
                writer.close()
                with suppress(Exception):
                    await asyncio.wait_for(writer.wait_closed(), timeout=0.2)

    async def generate(self, request: GatewayRequest) -> GatewayResponse:
        target_model = self._resolve_model(request.model or self._default_model)
        payload: dict[str, Any] = {
            "model": target_model,
            "messages": _to_ollama_messages(request.messages),
            "stream": request.stream,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens,
            },
        }
        if request.tools:
            payload["tools"] = _to_ollama_tools(request.tools)
        think_override = request.metadata.get("think", self.think)
        if think_override is not None:
            payload["think"] = bool(think_override)

        url = f"{self.base_url}/api/chat"
        allowed_tools = {t.name for t in request.tools}
        t_start = time.perf_counter()

        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_sec,
                transport=self._transport,
            ) as client:
                if request.stream:
                    result = await self._generate_stream(client, url, payload, t_start)
                else:
                    result = await self._generate_non_stream(client, url, payload, t_start)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise MacHostUnreachableError(
                f"Ollama host unreachable at {self.base_url}: {exc}"
            ) from exc
        except httpx.TimeoutException as exc:
            raise ProviderExecutionError(
                f"Ollama request timed out after {self.timeout_sec}s: {exc}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderExecutionError(f"Ollama HTTP error: {exc}") from exc

        total_latency_ms = max(0.0, (time.perf_counter() - t_start) * 1000.0)
        content: str = result["content"]
        tool_calls: list[ToolCall] = result["tool_calls"]
        if not tool_calls and allowed_tools:
            tool_calls = parse_fallback_tool_calls(content, allowed_tools)

        prompt_tokens = result["prompt_tokens"] or sum(
            estimate_tokens(m.content) for m in request.messages
        )
        completion_tokens = result["completion_tokens"] or (
            estimate_tokens(content)
            if content
            else estimate_tokens(json.dumps([tc.model_dump() for tc in tool_calls]))
            if tool_calls
            else 0
        )

        ttft_ms = result["ttft_ms"]
        if ttft_ms is None:
            ttft_ms = total_latency_ms

        eval_duration_ns = result["eval_duration_ns"]
        if eval_duration_ns and completion_tokens > 0:
            tokens_per_sec = completion_tokens / (eval_duration_ns / 1e9)
        elif completion_tokens > 0:
            gen_window_sec = max(total_latency_ms - ttft_ms, total_latency_ms, 1.0) / 1000.0
            tokens_per_sec = completion_tokens / gen_window_sec
        else:
            tokens_per_sec = 0.0

        metrics = GatewayMetrics(
            request_id=request.request_id,
            provider=self.name,
            model=result.get("model") or target_model,
            ttft_ms=round(ttft_ms, 2),
            total_latency_ms=round(total_latency_ms, 2),
            tokens_per_sec=round(tokens_per_sec, 2),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            tool_calls_count=len(tool_calls),
            status="OK",
        )
        return GatewayResponse(
            content=content,
            tool_calls=tool_calls,
            provider=self.name,
            model=metrics.model,
            metrics=metrics,
            finish_reason=result.get("finish_reason") or "stop",
            raw=result.get("raw"),
        )

    async def _generate_stream(
        self,
        client: httpx.AsyncClient,
        url: str,
        payload: dict[str, Any],
        t_start: float,
    ) -> dict[str, Any]:
        content_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        ttft_ms: float | None = None
        prompt_tokens = 0
        completion_tokens = 0
        eval_duration_ns = 0
        finish_reason = "stop"
        model_name: str | None = None
        last_chunk: dict[str, Any] | None = None

        async with client.stream("POST", url, json=payload) as resp:
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                raise ProviderExecutionError(
                    f"Ollama returned HTTP {resp.status_code}: {body[:300]}"
                )

            async for line in resp.aiter_lines():
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    chunk = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise ProviderExecutionError(
                        f"Invalid NDJSON chunk from Ollama: {stripped[:160]}"
                    ) from exc

                if "error" in chunk and chunk["error"]:
                    raise ProviderExecutionError(f"Ollama error: {chunk['error']}")

                last_chunk = chunk
                if isinstance(chunk.get("model"), str):
                    model_name = chunk["model"]

                msg = chunk.get("message") or {}
                delta_content = msg.get("content") or ""
                if delta_content:
                    if ttft_ms is None:
                        ttft_ms = (time.perf_counter() - t_start) * 1000.0
                    content_parts.append(delta_content)

                raw_tcs = msg.get("tool_calls")
                if raw_tcs:
                    parsed_tcs = _parse_native_tool_calls(raw_tcs)
                    if parsed_tcs:
                        if ttft_ms is None:
                            ttft_ms = (time.perf_counter() - t_start) * 1000.0
                        tool_calls.extend(parsed_tcs)

                if chunk.get("done"):
                    prompt_tokens = int(chunk.get("prompt_eval_count") or 0)
                    completion_tokens = int(chunk.get("eval_count") or 0)
                    eval_duration_ns = int(chunk.get("eval_duration") or 0)
                    finish_reason = str(chunk.get("done_reason") or "stop")

        return {
            "content": "".join(content_parts),
            "tool_calls": tool_calls,
            "ttft_ms": ttft_ms,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "eval_duration_ns": eval_duration_ns,
            "finish_reason": finish_reason,
            "model": model_name,
            "raw": last_chunk,
        }

    async def _generate_non_stream(
        self,
        client: httpx.AsyncClient,
        url: str,
        payload: dict[str, Any],
        t_start: float,
    ) -> dict[str, Any]:
        resp = await client.post(url, json=payload)
        if resp.status_code >= 400:
            raise ProviderExecutionError(
                f"Ollama returned HTTP {resp.status_code}: {resp.text[:300]}"
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderExecutionError(f"Invalid JSON response from Ollama: {exc}") from exc

        if "error" in data and data["error"]:
            raise ProviderExecutionError(f"Ollama error: {data['error']}")

        msg = data.get("message") or {}
        content = str(msg.get("content") or "")
        tool_calls = _parse_native_tool_calls(msg.get("tool_calls"))
        prompt_eval_ns = int(data.get("prompt_eval_duration") or 0)
        elapsed_ms = (time.perf_counter() - t_start) * 1000.0
        ttft_ms = (prompt_eval_ns / 1e6) if prompt_eval_ns > 0 else elapsed_ms

        return {
            "content": content,
            "tool_calls": tool_calls,
            "ttft_ms": ttft_ms,
            "prompt_tokens": int(data.get("prompt_eval_count") or 0),
            "completion_tokens": int(data.get("eval_count") or 0),
            "eval_duration_ns": int(data.get("eval_duration") or 0),
            "finish_reason": str(data.get("done_reason") or "stop"),
            "model": data.get("model"),
            "raw": data,
        }
