"""Domain-agnostic tool-calling agent registry, runner, and HITL approval state machine."""

from backend.core.agent.approval import (
    ActionTicket,
    ApprovalStateMachine,
    InvalidTransitionError,
    TicketNotFoundError,
)
from backend.core.agent.registry import (
    RegisteredTool,
    ToolExecutionError,
    ToolNotAllowedError,
    ToolRegistry,
    ToolValidationError,
)
from backend.core.agent.runner import AgentRunner, AgentRunResult, ToolTrace

__all__ = [
    "ActionTicket",
    "AgentRunResult",
    "AgentRunner",
    "ApprovalStateMachine",
    "InvalidTransitionError",
    "RegisteredTool",
    "TicketNotFoundError",
    "ToolExecutionError",
    "ToolNotAllowedError",
    "ToolRegistry",
    "ToolTrace",
    "ToolValidationError",
]
