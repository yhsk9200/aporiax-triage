"""FastAPI router for AI Ops triage execution and HITL action ticket approval."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from backend.api.gateway import get_gateway
from backend.api.incidents import RELATED_SERVICES, get_live_clients
from backend.config import get_settings
from backend.core.agent.approval import (
    ActionTicket,
    ApprovalStateMachine,
    InvalidTransitionError,
    TicketNotFoundError,
    TicketStatus,
)
from backend.core.agent.runner import AgentRunner, ToolTrace
from backend.core.gateway.base import (
    GatewayError,
    MacHostUnreachableError,
    ProviderExecutionError,
    ProviderUnavailableError,
    QueueFullError,
    QueueTimeoutError,
)
from backend.core.gateway.queue_gateway import ConcurrencyQueueGateway
from backend.core.gateway.rate_limiter import TriageRateLimiter, extract_client_ip
from backend.domains.aiops.live_clients import LiveClusterClients
from backend.domains.aiops.prompts import TRIAGE_SYSTEM_PROMPT, check_aiops_guardrail
from backend.domains.aiops.tools import (
    build_aiops_tool_registry,
    build_default_tool_context,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["agent"])


def _gateway_error_to_http_exception(exc: GatewayError) -> HTTPException:
    """Map structured gateway errors to safe, situation-specific Korean HTTP responses."""
    logger.warning(
        "Triage gateway error [%s / upstream=%s]: %s",
        exc.code,
        exc.upstream_status,
        exc,
    )
    if isinstance(exc, QueueFullError):
        return HTTPException(
            status_code=429,
            detail="동시 AI 분석 요청이 몰려 대기열이 가득 찼습니다. 잠시 후 다시 시도해 주세요.",
        )
    if isinstance(exc, QueueTimeoutError):
        return HTTPException(
            status_code=504,
            detail="AI 요청 대기열 처리 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.",
        )
    if isinstance(exc, (ProviderUnavailableError, MacHostUnreachableError)):
        return HTTPException(
            status_code=503,
            detail=(
                "현재 1순위 로컬 모델과 클라우드 예비 모델(Gemini) 모두 사용할 수 없는 상태입니다. "
                "잠시 후 다시 시도하거나 관리자에게 API 설정을 확인해 주세요."
            ),
        )
    if isinstance(exc, ProviderExecutionError):
        upstream = exc.upstream_status
        if upstream == 429:
            return HTTPException(
                status_code=429,
                detail="클라우드 AI 모델의 무료 호출 한도(분당/일일)에 도달했습니다. 잠시 후 다시 시도해 주세요.",
            )
        if upstream in {500, 502, 503}:
            return HTTPException(
                status_code=503,
                detail="외부 AI 모델(Gemini)이 일시적으로 혼잡합니다. 잠시 후 다시 시도해 주세요.",
            )
        if upstream == 504:
            return HTTPException(
                status_code=504,
                detail="AI 모델 응답 시간이 초과되었습니다. 질문을 조금 더 짧게 입력하거나 잠시 후 다시 시도해 주세요.",
            )
        if upstream in {401, 403}:
            return HTTPException(
                status_code=503,
                detail="클라우드 AI 모델 인증 설정에 문제가 발생했습니다. 관리자에게 문의해 주세요.",
            )
        if upstream in {400, 404}:
            return HTTPException(
                status_code=502,
                detail="AI 모델 요청 처리 중 설정 또는 형식 오류가 발생했습니다. 관리자가 서버 로그를 확인해야 합니다.",
            )
        return HTTPException(
            status_code=502,
            detail="AI 모델 응답 처리 중 일시적인 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
        )
    return HTTPException(
        status_code=503,
        detail="AI 모델 게이트웨이 처리 중 일시적인 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
    )


class LiveAlertContext(BaseModel):
    alertname: str = Field(..., min_length=1, max_length=200)
    service_id: str | None = Field(default=None, max_length=200)
    severity: str | None = Field(default=None, max_length=64)
    namespace: str | None = Field(default=None, max_length=200)
    pod: str | None = Field(default=None, max_length=200)
    container: str | None = Field(default=None, max_length=200)
    summary: str | None = Field(default=None, max_length=1000)
    description: str | None = Field(default=None, max_length=2000)
    timestamp: str | None = Field(default=None, max_length=100)


class TriageRequest(BaseModel):
    incident_id: str | None = Field(default=None, description="Optional incident ID (e.g., INC-101).")
    message: str = Field(..., min_length=1, max_length=4000, description="User triage prompt.")
    mode: Literal["drill", "live"] = "drill"
    max_steps: int | None = Field(default=None, ge=1, le=10)
    live_alert: LiveAlertContext | None = Field(
        default=None,
        description="Optional live Alertmanager alert payload for one-click triage.",
    )


class TriageResponse(BaseModel):
    incident_id: str | None = None
    mode: Literal["drill", "live"]
    answer: str
    tool_traces: list[ToolTrace] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    action_ticket: dict[str, Any] | None = None
    action_tickets: list[dict[str, Any]] = Field(default_factory=list)
    provider: str = ""
    model: str = ""
    steps_used: int = 0
    stopped_reason: str = "completed"
    fallback_triggered: bool = False
    total_latency_ms: float = 0.0


class TicketsListResponse(BaseModel):
    tickets: list[ActionTicket]
    count: int


class TicketDecisionRequest(BaseModel):
    reviewer_note: str = Field(default="", max_length=1000)


def _get_approval_sm() -> ApprovalStateMachine:
    return ApprovalStateMachine(Path(get_settings().runtime_db_path))


def get_triage_rate_limiter(request: Request) -> TriageRateLimiter:
    """Retrieve or lazily initialize the public triage rate limiter on app state."""
    limiter = getattr(request.app.state, "triage_rate_limiter", None)
    if limiter is None:
        settings = get_settings()
        limiter = TriageRateLimiter(
            per_ip_per_minute=settings.triage_rate_limit_per_ip_per_min,
            global_per_day=settings.triage_rate_limit_global_per_day,
        )
        request.app.state.triage_rate_limiter = limiter
    return limiter


def _load_incident_context(incident_id: str) -> str:
    db_path = Path(get_settings().runtime_db_path)
    if not db_path.exists():
        raise HTTPException(status_code=503, detail="Runtime SQLite database is not initialized.")
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            """
            SELECT incident_id, service_id, severity, title, status, detected_at
            FROM incidents
            WHERE incident_id = ?
            """,
            (incident_id,),
        ).fetchone()
    finally:
        conn.close()

    if row is None:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found.")

    related = RELATED_SERVICES.get(row["incident_id"], [])
    rel_line = f"\n- Related services to also inspect: {', '.join(related)}" if related else ""
    return (
        f"[Active Incident Context]\n"
        f"- incident_id: {row['incident_id']}\n"
        f"- primary service_id: {row['service_id']}\n"
        f"- severity: {row['severity']}\n"
        f"- status: {row['status']}\n"
        f"- title: {row['title']}\n"
        f"- detected_at: {row['detected_at']}{rel_line}"
    )


def _format_live_alert_context(alert: LiveAlertContext) -> str:
    """Format a live Alertmanager alert into a structured read-only triage context block."""
    lines = ["[Active Live Alert Context]"]
    fields = (
        ("alertname", alert.alertname),
        ("service_id", alert.service_id),
        ("severity", alert.severity),
        ("namespace", alert.namespace),
        ("pod", alert.pod),
        ("container", alert.container),
        ("summary", alert.summary),
        ("description", alert.description),
        ("timestamp", alert.timestamp),
    )
    for label, value in fields:
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned:
                lines.append(f"- {label}: {cleaned}")
    lines.append(
        "- Investigation instruction: Use Read-Only tools "
        "(get_service_metrics, get_recent_deployments, query_error_logs, "
        "search_runbook_rag) to diagnose the root cause and recommend safe remediation guidance."
    )
    return "\n".join(lines)


@router.post("/agent/triage", response_model=TriageResponse)
async def run_triage(
    payload: TriageRequest,
    request: Request,
    gateway: ConcurrencyQueueGateway = Depends(get_gateway),
    live_clients: LiveClusterClients = Depends(get_live_clients),
) -> TriageResponse:
    """Execute bounded tool-calling AI Ops triage and return traces, citations, and ticket."""
    limiter = get_triage_rate_limiter(request)
    allowed, retry_after, detail = limiter.check_and_record(extract_client_ip(request))
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=detail,
            headers={"Retry-After": str(retry_after)},
        )

    settings = get_settings()
    context_lines = [f"[Execution Mode: {payload.mode}]"]
    if payload.incident_id:
        context_lines.append(_load_incident_context(payload.incident_id.strip()))
    if payload.live_alert is not None:
        context_lines.append(_format_live_alert_context(payload.live_alert))
    context_prefix = "\n\n".join(context_lines)

    tool_ctx = build_default_tool_context(
        db_path=settings.runtime_db_path,
        live_clients=live_clients,
        active_provider_getter=lambda: gateway.get_status().active_provider,
        default_mode=payload.mode,
    )
    registry = build_aiops_tool_registry(tool_ctx, force_mode=payload.mode)

    # Allow tests/custom deployments to override runner options via app state if needed
    runner = AgentRunner(
        gateway=gateway,
        registry=registry,
        system_prompt=TRIAGE_SYSTEM_PROMPT,
        max_steps=payload.max_steps or settings.agent_max_steps,
        temperature=0.0,
        stream=False,
        pre_run_guard=check_aiops_guardrail,
    )
    try:
        result = await runner.run(payload.message, context_prefix=context_prefix)
    except GatewayError as exc:
        raise _gateway_error_to_http_exception(exc) from exc
    return TriageResponse(
        incident_id=payload.incident_id,
        mode=payload.mode,
        answer=result.answer,
        tool_traces=result.tool_traces,
        citations=result.citations,
        action_ticket=result.action_ticket,
        action_tickets=result.action_tickets,
        provider=result.provider,
        model=result.model,
        steps_used=result.steps_used,
        stopped_reason=result.stopped_reason,
        fallback_triggered=result.fallback_triggered,
        total_latency_ms=result.total_latency_ms,
    )


@router.get("/tickets", response_model=TicketsListResponse)
async def list_tickets(
    incident_id: str | None = Query(default=None),
    status: TicketStatus | None = Query(default=None),
) -> TicketsListResponse:
    """List action tickets ordered newest-first."""
    sm = _get_approval_sm()
    tickets = sm.list_tickets(incident_id=incident_id, status=status)
    return TicketsListResponse(tickets=tickets, count=len(tickets))


@router.post("/tickets/{ticket_id}/approve", response_model=ActionTicket)
async def approve_ticket(
    ticket_id: str,
    payload: TicketDecisionRequest | None = None,
) -> ActionTicket:
    """Approve a PENDING_APPROVAL action ticket (human-in-the-loop)."""
    sm = _get_approval_sm()
    note = payload.reviewer_note if payload is not None else ""
    try:
        return sm.approve(ticket_id, reviewer_note=note)
    except TicketNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/tickets/{ticket_id}/reject", response_model=ActionTicket)
async def reject_ticket(
    ticket_id: str,
    payload: TicketDecisionRequest | None = None,
) -> ActionTicket:
    """Reject a PENDING_APPROVAL action ticket (human-in-the-loop)."""
    sm = _get_approval_sm()
    note = payload.reviewer_note if payload is not None else ""
    try:
        return sm.reject(ticket_id, reviewer_note=note)
    except TicketNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
