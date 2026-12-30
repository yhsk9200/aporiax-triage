"""Cloud Gemini REST fallback provider adapter (gemini-3.5-flash-lite / gemini-3.5-flash)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import httpx

from backend.core.gateway.base import (
    ChatMessage,
    GatewayMetrics,
    GatewayRequest,
    GatewayResponse,
    ModelProvider,
    ProviderExecutionError,
    ProviderUnavailableError,
    ToolCall,
    ToolDefinition,
    estimate_tokens,
)

logger = logging.getLogger(__name__)

_RETRYABLE_UPSTREAM_STATUSES = frozenset({429, 500, 502, 503, 504})
_PRIMARY_RETRY_STATUSES = frozenset({500, 502, 503, 504})
_GEMINI_UNSUPPORTED_SCHEMA_KEYS = frozenset({"$schema", "additionalProperties"})


def _sanitize_schema(schema: Any) -> Any:
    """Strip JSON Schema keys rejected by the Gemini functionDeclarations API."""
    if isinstance(schema, dict):
        return {
            k: _sanitize_schema(v)
            for k, v in schema.items()
            if k not in _GEMINI_UNSUPPORTED_SCHEMA_KEYS
        }
    if isinstance(schema, list):
        return [_sanitize_schema(item) for item in schema]
    return schema


def _to_gemini_payload(request: GatewayRequest) -> dict[str, Any]:
    system_parts: list[dict[str, str]] = []
    contents: list[dict[str, Any]] = []

    for msg in request.messages:
        if msg.role == "system":
            if msg.content:
                system_parts.append({"text": msg.content})
        elif msg.role == "user":
            contents.append({"role": "user", "parts": [{"text": msg.content}]})
        elif msg.role == "assistant":
            parts: list[dict[str, Any]] = []
            if msg.content:
                parts.append({"text": msg.content})
            for tc in msg.tool_calls:
                fc_part: dict[str, Any] = {
                    "functionCall": {
                        "name": tc.name,
                        "args": tc.arguments,
                    },
                    "thoughtSignature": tc.thought_signature or "skip_thought_signature_validator",
                }
                parts.append(fc_part)
            if parts:
                contents.append({"role": "model", "parts": parts})
        elif msg.role == "tool":
            response_obj: dict[str, Any]
            try:
                parsed = json.loads(msg.content) if msg.content else {}
                response_obj = parsed if isinstance(parsed, dict) else {"result": parsed}
            except json.JSONDecodeError:
                response_obj = {"result": msg.content}
            contents.append(
                {
                    "role": "user",
                    "parts": [
                        {
                            "functionResponse": {
                                "name": msg.name or "tool_result",
                                "response": response_obj,
                            }
                        }
                    ],
                }
            )

    payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {
            "temperature": request.temperature,
            "maxOutputTokens": request.max_tokens,
        },
    }
    if system_parts:
        payload["system_instruction"] = {"parts": system_parts}
    if request.tools:
        payload["tools"] = [_to_gemini_tools(request.tools)]
    return payload


def _to_gemini_tools(tools: list[ToolDefinition]) -> dict[str, Any]:
    return {
        "functionDeclarations": [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": _sanitize_schema(tool.parameters),
            }
            for tool in tools
        ]
    }


def _parse_gemini_parts(data: dict[str, Any]) -> tuple[list[str], list[ToolCall], str]:
    texts: list[str] = []
    tool_calls: list[ToolCall] = []
    finish_reason = "stop"

    candidates = data.get("candidates") or []
    if not candidates:
        return texts, tool_calls, finish_reason

    first = candidates[0]
    if first.get("finishReason"):
        finish_reason = str(first["finishReason"]).lower()

    parts = (first.get("content") or {}).get("parts") or []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if isinstance(part.get("text"), str) and not part.get("thought"):
            texts.append(part["text"])
        if isinstance(part.get("functionCall"), dict):
            fc = part["functionCall"]
            name = fc.get("name")
            if isinstance(name, str) and name:
                args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                raw_sig = part.get("thoughtSignature") or part.get("thought_signature")
                sig = raw_sig.strip() if isinstance(raw_sig, str) and raw_sig.strip() else None
                tool_calls.append(ToolCall(name=name, arguments=args, thought_signature=sig))
    return texts, tool_calls, finish_reason


class GeminiProvider(ModelProvider):
    """Cloud Gemini REST API adapter used as zero-downtime fallback provider."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-3.5-flash-lite",
        *,
        fallback_model: str = "gemini-3.5-flash",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_sec: float = 45.0,
        retry_backoff_sec: float = 0.8,
        allow_simulation: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        self._default_model = model
        self.fallback_model = fallback_model
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec
        self.retry_backoff_sec = max(0.0, retry_backoff_sec)
        self.allow_simulation = allow_simulation
        self._transport = transport

    @property
    def name(self) -> str:
        return "gemini"

    @property
    def default_model(self) -> str:
        return self._default_model

    @property
    def is_configured(self) -> bool:
        return self.api_key is not None

    async def health_check(self, timeout_sec: float = 1.5) -> bool:
        return self.is_configured or self.allow_simulation

    def _simulate_response(self, request: GatewayRequest, target_model: str) -> GatewayResponse:
        last_user = next(
            (m.content for m in reversed(request.messages) if m.role == "user"),
            "",
        )
        content = (
            f"[Simulated Gemini Fallback ({target_model})] "
            "GEMINI_API_KEY is not configured; returning deterministic fallback response"
            + (f" for query: {last_user[:120]}" if last_user else ".")
        )
        prompt_tokens = sum(estimate_tokens(m.content) for m in request.messages)
        completion_tokens = estimate_tokens(content)
        metrics = GatewayMetrics(
            request_id=request.request_id,
            provider=self.name,
            model=f"{target_model}-simulated",
            ttft_ms=18.0,
            total_latency_ms=42.0,
            tokens_per_sec=round(completion_tokens / 0.024, 2) if completion_tokens else 0.0,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            tool_calls_count=0,
            status="SIMULATED_OK",
        )
        return GatewayResponse(
            content=content,
            tool_calls=[],
            provider=self.name,
            model=metrics.model,
            metrics=metrics,
            raw={"simulated": True},
        )

    async def generate(self, request: GatewayRequest) -> GatewayResponse:
        primary_model = (request.model or self._default_model).strip()
        if not self.api_key:
            if self.allow_simulation:
                return self._simulate_response(request, primary_model)
            raise ProviderUnavailableError(
                "GEMINI_API_KEY is not configured; Cloud Gemini fallback is unavailable."
            )

        payload = _to_gemini_payload(request)
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }
        use_stream = request.stream
        action = "streamGenerateContent?alt=sse" if use_stream else "generateContent"

        async def _attempt_model(
            client: httpx.AsyncClient,
            model_name: str,
            t_attempt_start: float,
        ) -> dict[str, Any]:
            url = f"{self.base_url}/models/{model_name}:{action}"
            try:
                if use_stream:
                    return await self._call_stream(client, url, headers, payload, t_attempt_start)
                return await self._call_json(client, url, headers, payload, t_attempt_start)
            except httpx.TimeoutException as exc:
                raise ProviderExecutionError(
                    f"Gemini request timed out after {self.timeout_sec}s: {exc}",
                    upstream_status=504,
                ) from exc
            except httpx.HTTPError as exc:
                raise ProviderExecutionError(
                    f"Gemini HTTP error: {exc}",
                    upstream_status=502,
                ) from exc

        t_start = time.perf_counter()
        used_model = primary_model
        async with httpx.AsyncClient(
            timeout=self.timeout_sec,
            transport=self._transport,
        ) as client:
            try:
                result = await _attempt_model(client, primary_model, t_start)
            except ProviderExecutionError as first_err:
                latest_err: ProviderExecutionError | None = first_err
                if first_err.upstream_status in _PRIMARY_RETRY_STATUSES:
                    logger.warning(
                        "Gemini model '%s' failed with upstream_status=%s; retrying once after %.2fs backoff.",
                        primary_model,
                        first_err.upstream_status,
                        self.retry_backoff_sec,
                    )
                    if self.retry_backoff_sec > 0:
                        await asyncio.sleep(self.retry_backoff_sec)
                    try:
                        result = await _attempt_model(client, primary_model, t_start)
                        latest_err = None
                    except ProviderExecutionError as retry_err:
                        latest_err = retry_err

                if latest_err is not None:
                    secondary_model = (self.fallback_model or "").strip()
                    if (
                        latest_err.upstream_status in _RETRYABLE_UPSTREAM_STATUSES
                        and secondary_model
                        and secondary_model != primary_model
                    ):
                        logger.warning(
                            "Gemini switching from '%s' to fallback model '%s' after upstream_status=%s.",
                            primary_model,
                            secondary_model,
                            latest_err.upstream_status,
                        )
                        used_model = secondary_model
                        result = await _attempt_model(client, secondary_model, t_start)
                    else:
                        raise latest_err

        total_latency_ms = max(0.0, (time.perf_counter() - t_start) * 1000.0)
        content: str = result["content"]
        tool_calls: list[ToolCall] = result["tool_calls"]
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
        ttft_ms = result["ttft_ms"] if result["ttft_ms"] is not None else total_latency_ms
        gen_window_sec = max(total_latency_ms - ttft_ms, total_latency_ms, 1.0) / 1000.0
        tokens_per_sec = completion_tokens / gen_window_sec if completion_tokens > 0 else 0.0

        metrics = GatewayMetrics(
            request_id=request.request_id,
            provider=self.name,
            model=used_model,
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
            model=used_model,
            metrics=metrics,
            finish_reason=result["finish_reason"],
            raw=result["raw"],
        )

    async def _call_stream(
        self,
        client: httpx.AsyncClient,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        t_start: float,
    ) -> dict[str, Any]:
        texts: list[str] = []
        tool_calls: list[ToolCall] = []
        ttft_ms: float | None = None
        prompt_tokens = 0
        completion_tokens = 0
        finish_reason = "stop"
        last_chunk: dict[str, Any] | None = None

        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                raise ProviderExecutionError(
                    f"Gemini returned HTTP {resp.status_code}: {body[:300]}",
                    upstream_status=resp.status_code,
                )

            content_type = resp.headers.get("content-type", "").lower()
            if "event-stream" not in content_type:
                raw_bytes = await resp.aread()
                try:
                    data = json.loads(raw_bytes.decode("utf-8"))
                except ValueError as exc:
                    raise ProviderExecutionError(f"Invalid JSON from Gemini: {exc}") from exc
                t, tcs, fr = _parse_gemini_parts(data)
                usage = data.get("usageMetadata") or {}
                return {
                    "content": "".join(t),
                    "tool_calls": tcs,
                    "ttft_ms": (time.perf_counter() - t_start) * 1000.0,
                    "prompt_tokens": int(usage.get("promptTokenCount") or 0),
                    "completion_tokens": int(usage.get("candidatesTokenCount") or 0),
                    "finish_reason": fr,
                    "raw": data,
                }

            async for line in resp.aiter_lines():
                stripped = line.strip()
                if not stripped or not stripped.startswith("data:"):
                    continue
                data_str = stripped[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError as exc:
                    raise ProviderExecutionError(
                        f"Invalid SSE JSON from Gemini: {data_str[:160]}"
                    ) from exc

                last_chunk = chunk
                t, tcs, fr = _parse_gemini_parts(chunk)
                if t or tcs:
                    if ttft_ms is None:
                        ttft_ms = (time.perf_counter() - t_start) * 1000.0
                    texts.extend(t)
                    tool_calls.extend(tcs)
                finish_reason = fr
                usage = chunk.get("usageMetadata") or {}
                if usage.get("promptTokenCount"):
                    prompt_tokens = int(usage["promptTokenCount"])
                if usage.get("candidatesTokenCount"):
                    completion_tokens = int(usage["candidatesTokenCount"])

        return {
            "content": "".join(texts),
            "tool_calls": tool_calls,
            "ttft_ms": ttft_ms,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "finish_reason": finish_reason,
            "raw": last_chunk,
        }

    async def _call_json(
        self,
        client: httpx.AsyncClient,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        t_start: float,
    ) -> dict[str, Any]:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise ProviderExecutionError(
                f"Gemini returned HTTP {resp.status_code}: {resp.text[:300]}",
                upstream_status=resp.status_code,
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderExecutionError(f"Invalid JSON from Gemini: {exc}") from exc

        t, tcs, fr = _parse_gemini_parts(data)
        usage = data.get("usageMetadata") or {}
        return {
            "content": "".join(t),
            "tool_calls": tcs,
            "ttft_ms": (time.perf_counter() - t_start) * 1000.0,
            "prompt_tokens": int(usage.get("promptTokenCount") or 0),
            "completion_tokens": int(usage.get("candidatesTokenCount") or 0),
            "finish_reason": fr,
            "raw": data,
        }
