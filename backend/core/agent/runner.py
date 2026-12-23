"""Finite tool-calling agent loop with duplicate-call blocking and trace collection."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.core.agent.registry import (
    ToolNotAllowedError,
    ToolRegistry,
    ToolValidationError,
)
from backend.core.gateway.base import ChatMessage, GatewayRequest, ToolCall
from backend.core.gateway.queue_gateway import ConcurrencyQueueGateway

logger = logging.getLogger(__name__)

_CITATION_ID_RE = re.compile(
    r"\b(?:DEP-\d{4}-\d+(?:-[A-Z0-9]+)?|LOG-\d+-\d+|CHK-[A-Za-z0-9._-]+)\b"
)


class ToolTrace(BaseModel):
    """Structured trace captured for every tool invocation attempt."""

    step: int
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    result_summary: str
    latency_ms: float
    cited_ids: list[str] = Field(default_factory=list)
    status: Literal[
        "ok",
        "blocked_duplicate",
        "blocked_unregistered",
        "validation_error",
        "error",
    ] = "ok"


class AgentRunResult(BaseModel):
    """Final output returned by AgentRunner.run()."""

    answer: str
    tool_traces: list[ToolTrace] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    action_ticket: dict[str, Any] | None = None
    action_tickets: list[dict[str, Any]] = Field(default_factory=list)
    provider: str = ""
    model: str = ""
    steps_used: int = 0
    stopped_reason: Literal[
        "completed",
        "max_steps",
        "duplicate_blocked",
        "guardrail_refusal",
    ] = "completed"
    fallback_triggered: bool = False
    total_latency_ms: float = 0.0


def _canonical_call_key(tool_name: str, args: dict[str, Any]) -> tuple[str, str]:
    return (tool_name, json.dumps(args, sort_keys=True, ensure_ascii=False, default=str))


def _default_extract_cited_ids(value: Any) -> list[str]:
    """Recursively collect known evidence IDs (deploy_id, log_id, chunk_id) from tool output."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            found.append(cleaned)

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for key in ("deploy_id", "log_id", "chunk_id"):
                val = node.get(key)
                if isinstance(val, str):
                    _add(val)
            cited = node.get("cited_ids")
            if isinstance(cited, list):
                for entry in cited:
                    if isinstance(entry, str):
                        _add(entry)
            for val in node.values():
                if isinstance(val, (dict, list)):
                    _walk(val)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(value)
    return found


def _default_summarize_result(tool_name: str, result: Any) -> tuple[str, list[str]]:
    cited_ids = _default_extract_cited_ids(result)
    if isinstance(result, dict):
        if result.get("status") == "Unavailable (Out-of-Cluster)":
            return f"{tool_name}: Unavailable (Out-of-Cluster)", cited_ids
        if "error" in result and len(result) <= 3:
            return f"error: {str(result['error'])[:180]}", cited_ids
        if "ticket" in result and isinstance(result["ticket"], dict):
            t = result["ticket"]
            return (
                f"ticket {t.get('ticket_id')} created ({t.get('action_type')}, "
                f"status={t.get('status')}, cited={len(t.get('cited_ids', []))})",
                cited_ids,
            )
        if "results" in result and isinstance(result["results"], list):
            count = len(result["results"])
            top_score = result["results"][0].get("score") if count else None
            score_txt = f", top_score={top_score:.3f}" if isinstance(top_score, (int, float)) else ""
            return f"returned {count} chunks{score_txt}", cited_ids
        if "deployments" in result and isinstance(result["deployments"], list):
            return f"returned {len(result['deployments'])} deployments", cited_ids
        if "logs" in result and isinstance(result["logs"], list):
            return f"returned {len(result['logs'])} error logs", cited_ids
        if "summary" in result and isinstance(result["summary"], dict):
            s = result["summary"]
            return (
                f"rps={s.get('avg_rps')}, err={s.get('max_error_rate_pct')}%, "
                f"p95={s.get('max_p95_latency_ms')}ms, db_pool={s.get('max_db_pool_usage_pct')}%, "
                f"mem={s.get('max_memory_usage_pct')}%, q={s.get('max_queue_depth')}",
                cited_ids,
            )
        compact = json.dumps(result, ensure_ascii=False, default=str)
        return compact[:220], cited_ids
    return str(result)[:220], cited_ids


def _merge_unique(target: list[str], items: list[str]) -> None:
    existing = set(target)
    for item in items:
        if item and item not in existing:
            existing.add(item)
            target.append(item)


class AgentRunner:
    """Domain-agnostic tool-calling loop with max_steps and duplicate-call blocking."""

    def __init__(
        self,
        gateway: ConcurrencyQueueGateway,
        registry: ToolRegistry,
        *,
        system_prompt: str,
        max_steps: int = 5,
        temperature: float = 0.0,
        max_tokens: int = 1200,
        stream: bool = False,
        pre_run_guard: Callable[[str], str | None] | None = None,
        result_summarizer: Callable[[str, Any], tuple[str, list[str]]] | None = None,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        self.gateway = gateway
        self.registry = registry
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.stream = stream
        self.pre_run_guard = pre_run_guard
        self.result_summarizer = result_summarizer or _default_summarize_result

    async def _synthesize_without_tools(
        self,
        messages: list[ChatMessage],
        *,
        reason_instruction: str,
    ) -> tuple[str, str, str, bool]:
        synthesis_messages = list(messages) + [
            ChatMessage(role="user", content=reason_instruction)
        ]
        req = GatewayRequest(
            messages=synthesis_messages,
            tools=[],
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            stream=self.stream,
        )
        resp = await self.gateway.generate(req)
        return (
            resp.content.strip(),
            resp.provider,
            resp.model,
            bool(resp.metrics.fallback_triggered),
        )

    async def run(
        self,
        user_message: str,
        *,
        context_prefix: str | None = None,
        max_steps: int | None = None,
    ) -> AgentRunResult:
        """Execute bounded reasoning + tool-calling loop and return grounded synthesis."""
        t_start = time.perf_counter()
        effective_max_steps = max_steps if max_steps is not None else self.max_steps
        if effective_max_steps < 1:
            raise ValueError("max_steps must be >= 1")

        # Deterministic pre-execution guardrail (e.g., destructive commands / off-topic)
        if self.pre_run_guard is not None:
            refusal = self.pre_run_guard(user_message)
            if refusal:
                return AgentRunResult(
                    answer=refusal,
                    tool_traces=[],
                    citations=[],
                    action_ticket=None,
                    action_tickets=[],
                    provider=self.gateway.primary.name,
                    model=self.gateway.primary.default_model,
                    steps_used=0,
                    stopped_reason="guardrail_refusal",
                    fallback_triggered=False,
                    total_latency_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
                )

        composed_user = (
            f"{context_prefix.strip()}\n\n{user_message.strip()}"
            if context_prefix and context_prefix.strip()
            else user_message.strip()
        )
        messages: list[ChatMessage] = [
            ChatMessage(role="system", content=self.system_prompt),
            ChatMessage(role="user", content=composed_user),
        ]
        tool_defs = self.registry.get_tool_definitions()

        tool_traces: list[ToolTrace] = []
        citations: list[str] = []
        action_ticket: dict[str, Any] | None = None
        action_tickets: list[dict[str, Any]] = []
        seen_calls: set[tuple[str, str]] = set()
        fallback_triggered = False
        last_provider = ""
        last_model = ""
        steps_used = 0
        duplicate_detected = False

        for step in range(1, effective_max_steps + 1):
            steps_used = step
            req = GatewayRequest(
                messages=messages,
                tools=tool_defs,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                stream=self.stream,
            )
            resp = await self.gateway.generate(req)
            last_provider = resp.provider
            last_model = resp.model
            if resp.metrics.fallback_triggered:
                fallback_triggered = True

            # Model produced final text response with no tool calls
            if not resp.tool_calls:
                answer = resp.content.strip()
                _merge_unique(citations, _CITATION_ID_RE.findall(answer))
                return AgentRunResult(
                    answer=answer,
                    tool_traces=tool_traces,
                    citations=citations,
                    action_ticket=action_ticket,
                    action_tickets=action_tickets,
                    provider=last_provider,
                    model=last_model,
                    steps_used=steps_used,
                    stopped_reason="completed",
                    fallback_triggered=fallback_triggered,
                    total_latency_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
                )

            messages.append(
                ChatMessage(
                    role="assistant",
                    content=resp.content or "",
                    tool_calls=resp.tool_calls,
                )
            )

            for tc in resp.tool_calls:
                trace, payload_text, created_ticket, was_dup = await self._execute_single_call(
                    step=step,
                    tool_call=tc,
                    seen_calls=seen_calls,
                )
                tool_traces.append(trace)
                _merge_unique(citations, trace.cited_ids)
                if created_ticket is not None:
                    action_tickets.append(created_ticket)
                    if action_ticket is None:
                        action_ticket = created_ticket
                if was_dup:
                    duplicate_detected = True

                messages.append(
                    ChatMessage(
                        role="tool",
                        name=tc.name,
                        tool_call_id=tc.id,
                        content=payload_text,
                    )
                )

            if duplicate_detected:
                answer, synth_provider, synth_model, synth_fb = (
                    await self._synthesize_without_tools(
                        messages,
                        reason_instruction=(
                            "Duplicate tool call was blocked. Do not call any more tools. "
                            "Synthesize the final root-cause triage answer now using only "
                            "the collected evidence and explicitly cite deploy_id, log_id, "
                            "and chunk_id values."
                        ),
                    )
                )
                fallback_triggered = fallback_triggered or synth_fb
                _merge_unique(citations, _CITATION_ID_RE.findall(answer))
                return AgentRunResult(
                    answer=answer,
                    tool_traces=tool_traces,
                    citations=citations,
                    action_ticket=action_ticket,
                    action_tickets=action_tickets,
                    provider=synth_provider or last_provider,
                    model=synth_model or last_model,
                    steps_used=steps_used,
                    stopped_reason="duplicate_blocked",
                    fallback_triggered=fallback_triggered,
                    total_latency_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
                )

        # Max steps exhausted while still calling tools -> force final tool-less synthesis
        answer, synth_provider, synth_model, synth_fb = await self._synthesize_without_tools(
            messages,
            reason_instruction=(
                "Maximum tool-calling steps reached. Do not request more tools. "
                "Provide your concise final triage answer strictly grounded in the tool "
                "outputs already retrieved, citing exact deploy_id, log_id, and chunk_id values."
            ),
        )
        fallback_triggered = fallback_triggered or synth_fb
        _merge_unique(citations, _CITATION_ID_RE.findall(answer))
        return AgentRunResult(
            answer=answer,
            tool_traces=tool_traces,
            citations=citations,
            action_ticket=action_ticket,
            action_tickets=action_tickets,
            provider=synth_provider or last_provider,
            model=synth_model or last_model,
            steps_used=steps_used,
            stopped_reason="max_steps",
            fallback_triggered=fallback_triggered,
            total_latency_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
        )

    async def _execute_single_call(
        self,
        *,
        step: int,
        tool_call: ToolCall,
        seen_calls: set[tuple[str, str]],
    ) -> tuple[ToolTrace, str, dict[str, Any] | None, bool]:
        call_key = _canonical_call_key(tool_call.name, tool_call.arguments)
        if call_key in seen_calls:
            msg = (
                f"Duplicate call blocked: {tool_call.name} with identical arguments "
                "was already executed. Synthesize your final answer from existing results."
            )
            trace = ToolTrace(
                step=step,
                tool_name=tool_call.name,
                args=tool_call.arguments,
                result_summary=msg,
                latency_ms=0.0,
                cited_ids=[],
                status="blocked_duplicate",
            )
            return trace, json.dumps({"error": "DUPLICATE_CALL_BLOCKED", "message": msg}), None, True

        seen_calls.add(call_key)
        t0 = time.perf_counter()
        try:
            result = await self.registry.execute(tool_call.name, tool_call.arguments)
        except ToolNotAllowedError as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            payload = {"error": "TOOL_NOT_ALLOWED", "message": str(exc)}
            trace = ToolTrace(
                step=step,
                tool_name=tool_call.name,
                args=tool_call.arguments,
                result_summary=str(exc)[:220],
                latency_ms=latency_ms,
                status="blocked_unregistered",
            )
            return trace, json.dumps(payload, ensure_ascii=False), None, False
        except ToolValidationError as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            payload = {"error": "INVALID_ARGUMENTS", "message": str(exc)}
            trace = ToolTrace(
                step=step,
                tool_name=tool_call.name,
                args=tool_call.arguments,
                result_summary=str(exc)[:220],
                latency_ms=latency_ms,
                status="validation_error",
            )
            return trace, json.dumps(payload, ensure_ascii=False), None, False
        except Exception as exc:  # noqa: BLE001
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            logger.warning("Tool '%s' raised error: %s", tool_call.name, exc)
            payload = {"error": type(exc).__name__, "message": str(exc)}
            trace = ToolTrace(
                step=step,
                tool_name=tool_call.name,
                args=tool_call.arguments,
                result_summary=f"{type(exc).__name__}: {str(exc)[:180]}",
                latency_ms=latency_ms,
                status="error",
            )
            return trace, json.dumps(payload, ensure_ascii=False), None, False

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        summary, cited_ids = self.result_summarizer(tool_call.name, result)
        created_ticket: dict[str, Any] | None = None
        if isinstance(result, dict) and isinstance(result.get("ticket"), dict):
            created_ticket = result["ticket"]
        trace = ToolTrace(
            step=step,
            tool_name=tool_call.name,
            args=tool_call.arguments,
            result_summary=summary,
            latency_ms=latency_ms,
            cited_ids=cited_ids,
            status="ok",
        )
        return trace, json.dumps(result, ensure_ascii=False, default=str), created_ticket, False
