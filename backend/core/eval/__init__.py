"""Domain-agnostic evaluation runner and markdown reporter."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from backend.core.eval.reporter import render_markdown_report, write_markdown_report
    from backend.core.eval.runner import (
        EvalCase,
        EvalCaseResult,
        EvalCategorySummary,
        EvalDataset,
        EvalReport,
        EvalRunner,
        load_golden_dataset,
        score_eval_case,
    )

__all__ = [
    "EvalCase",
    "EvalCaseResult",
    "EvalCategorySummary",
    "EvalDataset",
    "EvalReport",
    "EvalRunner",
    "load_golden_dataset",
    "render_markdown_report",
    "score_eval_case",
    "write_markdown_report",
]


def __getattr__(name: str) -> Any:
    if name in {"render_markdown_report", "write_markdown_report"}:
        from backend.core.eval import reporter

        return getattr(reporter, name)
    if name in {
        "EvalCase",
        "EvalCaseResult",
        "EvalCategorySummary",
        "EvalDataset",
        "EvalReport",
        "EvalRunner",
        "load_golden_dataset",
        "score_eval_case",
    }:
        from backend.core.eval import runner

        return getattr(runner, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
