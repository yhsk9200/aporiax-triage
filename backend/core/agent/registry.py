"""Pydantic v2 schema-validated ToolRegistry (allow-list only)."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from backend.core.gateway.base import ToolDefinition


class ToolNotAllowedError(KeyError):
    """Raised when attempting to invoke a tool that is not registered."""


class ToolValidationError(ValueError):
    """Raised when tool arguments fail Pydantic v2 schema validation."""


class ToolExecutionError(RuntimeError):
    """Raised when a registered tool fails unexpectedly during execution."""


@dataclass(frozen=True)
class RegisteredTool:
    """Metadata and callable binding for a single allowed tool."""

    name: str
    description: str
    args_model: type[BaseModel]
    handler: Callable[..., Any]
    is_write_proposal: bool = False


class ToolRegistry:
    """Explicit allow-list registry ensuring only safe tools can be exposed or executed."""

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(
        self,
        *,
        name: str,
        description: str,
        args_model: type[BaseModel],
        handler: Callable[..., Any],
        is_write_proposal: bool = False,
    ) -> None:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Tool name must be non-empty.")
        if clean_name in self._tools:
            raise ValueError(f"Tool '{clean_name}' is already registered.")
        if not (isinstance(args_model, type) and issubclass(args_model, BaseModel)):
            raise TypeError("args_model must be a Pydantic BaseModel subclass.")
        self._tools[clean_name] = RegisteredTool(
            name=clean_name,
            description=description.strip(),
            args_model=args_model,
            handler=handler,
            is_write_proposal=is_write_proposal,
        )

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    def get(self, name: str) -> RegisteredTool:
        if name not in self._tools:
            raise ToolNotAllowedError(
                f"Tool '{name}' is not registered and cannot be executed."
            )
        return self._tools[name]

    def list_tool_names(self) -> list[str]:
        return list(self._tools.keys())

    def get_tool_definitions(self) -> list[ToolDefinition]:
        """Export registered tools as standardized gateway ToolDefinition schemas."""
        definitions: list[ToolDefinition] = []
        for tool in self._tools.values():
            schema = tool.args_model.model_json_schema()
            schema.pop("title", None)
            definitions.append(
                ToolDefinition(
                    name=tool.name,
                    description=tool.description,
                    parameters=schema,
                )
            )
        return definitions

    async def execute(self, name: str, arguments: dict[str, Any]) -> Any:
        """Validate args with Pydantic v2 and invoke the registered handler."""
        tool = self.get(name)
        if not isinstance(arguments, dict):
            raise ToolValidationError(
                f"Tool '{name}' arguments must be a JSON object, got {type(arguments).__name__}."
            )
        try:
            validated = tool.args_model.model_validate(arguments)
        except ValidationError as exc:
            raise ToolValidationError(
                f"Invalid arguments for tool '{name}': {exc.errors()}"
            ) from exc

        kwargs = validated.model_dump()
        result = tool.handler(**kwargs)
        if inspect.isawaitable(result):
            return await result
        return result
