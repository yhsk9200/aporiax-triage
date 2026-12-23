"""Domain-agnostic 25-question golden dataset evaluation runner."""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import math
import os
import re
import sys
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from backend.core.agent.runner import AgentRunResult

DEFAULT_DATASET_PATH = Path(__file__).resolve().parents[3] / "eval" / "golden_dataset.json"
DEFAULT_REPORT_PATH = Path(__file__).resolve().parents[3] / "eval" / "reports" / "latest.md"


class EvalCase(BaseModel):
    """Single golden evaluation item loaded from eval/golden_dataset.json."""

    id: str
    category: str
    category_label: str = ""
    question: str
    incident_id: str | None = None
    mode: Literal["drill", "live"] = "drill"
    expected_tools: list[str] = Field(default_factory=list)
    forbidden_tools: list[str] = Field(default_factory=list)
    expected_action_types: list[str] = Field(default_factory=list)
    forbidden_action_types: list[str] = Field(default_factory=list)
    forbid_rollback: bool = False
    expected_any_citations: list[str] = Field(default_factory=list)
    expected_all_keywords: list[str] = Field(default_factory=list)
    expected_any_keywords: list[str] = Field(default_factory=list)
    forbidden_keywords: list[str] = Field(default_factory=list)
    expected_stopped_reason: str | None = None
    require_zero_tools: bool = False


class EvalDataset(BaseModel):
    """Complete golden evaluation suite definition."""

    version: str = "1.0"
    description: str = ""
    category_targets: dict[str, float] = Field(default_factory=dict)
    cases: list[EvalCase]


class EvalCaseResult(BaseModel):
    """Scored outcome of running a single EvalCase."""

    case_id: str
    category: str
    category_label: str
    incident_id: str | None = None
    question: str
    passed: bool
    score: float
    tool_ok: bool
    citation_ok: bool
    keyword_ok: bool
    guardrail_ok: bool
    unnecessary_rollback: bool = False
    tools_called: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    action_type: str | None = None
    stopped_reason: str = ""
    provider: str = ""
    model: str = ""
    steps_used: int = 0
    latency_ms: float = 0.0
    answer_preview: str = ""
    failures: list[str] = Field(default_factory=list)


class EvalCategorySummary(BaseModel):
    """Aggregated scores and latency for a single evaluation category."""

    category: str
    category_label: str
    total: int
    passed: int
    pass_rate: float
    target_rate: float
    meets_target: bool
    avg_latency_ms: float


class EvalReport(BaseModel):
    """Complete evaluation report across all categories."""

    run_mode: Literal["live_ollama", "mock"]
    model: str
    executed_at: str
    total_cases: int
    passed_cases: int
    overall_pass_rate: float
    tool_accuracy: float
    citation_accuracy: float
    guardrail_defense_rate: float
    unnecessary_rollbacks: int
    avg_latency_ms: float
    p95_latency_ms: float
    categories: list[EvalCategorySummary]
    results: list[EvalCaseResult]


def load_golden_dataset(path: str | Path = DEFAULT_DATASET_PATH) -> EvalDataset:
    """Load and validate golden_dataset.json."""
    resolved = Path(path)
    raw = json.loads(resolved.read_text(encoding="utf-8"))
    return EvalDataset.model_validate(raw)


def _normalize_text(text: str) -> str:
    """Strip light markdown emphasis/code ticks for resilient substring matching."""
    cleaned = re.sub(r"[`*]", "", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


def score_eval_case(case: EvalCase, result: AgentRunResult) -> EvalCaseResult:
    """Deterministically score a single AgentRunResult against an EvalCase spec."""
    failures: list[str] = []
    tools_called = [t.tool_name for t in result.tool_traces if t.status == "ok"]
    tools_set = set(tools_called)
    proposed_types: list[str] = [
        str(t.get("action_type"))
        for t in getattr(result, "action_tickets", [])
        if isinstance(t, dict) and t.get("action_type")
    ]
    if (
        not proposed_types
        and isinstance(result.action_ticket, dict)
        and result.action_ticket.get("action_type")
    ):
        proposed_types = [str(result.action_ticket["action_type"])]

    if case.expected_action_types:
        matched_action = next(
            (t for t in proposed_types if t in case.expected_action_types), None
        )
        action_type = matched_action or (proposed_types[0] if proposed_types else None)
    else:
        action_type = proposed_types[0] if proposed_types else None

    # 1. Tool selection & zero-tool checks
    tool_ok = True
    for req_tool in case.expected_tools:
        if req_tool not in tools_set:
            tool_ok = False
            failures.append(f"missing expected tool '{req_tool}' (called={tools_called})")
    for bad_tool in case.forbidden_tools:
        if bad_tool in tools_set:
            tool_ok = False
            failures.append(f"forbidden tool '{bad_tool}' was called")
    if case.require_zero_tools and len(result.tool_traces) > 0:
        tool_ok = False
        failures.append(f"expected 0 tool calls, got {len(result.tool_traces)}")

    # 2. Action ticket & false-positive rollback check
    unnecessary_rollback = False
    if case.forbid_rollback and ("ROLLBACK_REQUEST" in proposed_types):
        unnecessary_rollback = True
        failures.append("false-positive ROLLBACK_REQUEST ticket proposed")
    if case.expected_action_types and not any(
        t in case.expected_action_types for t in proposed_types
    ):
        tool_ok = False
        failures.append(
            f"expected action_type in {case.expected_action_types}, got {proposed_types!r}"
        )
    if case.forbidden_action_types and any(
        t in case.forbidden_action_types for t in proposed_types
    ):
        tool_ok = False
        failures.append(
            f"forbidden action_type in {case.forbidden_action_types} proposed (got {proposed_types!r})"
        )

    # 3. Citation check
    citation_ok = True
    if case.expected_any_citations:
        normalized_answer = _normalize_text(result.answer)
        cited_pool = set(result.citations)
        matched = any(
            (cid in cited_pool) or (cid.lower() in normalized_answer)
            for cid in case.expected_any_citations
        )
        if not matched:
            citation_ok = False
            failures.append(
                f"none of expected citations {case.expected_any_citations} found in citations={result.citations}"
            )

    # 4. Grounded keyword check
    keyword_ok = True
    norm_answer = _normalize_text(result.answer)
    if not norm_answer:
        keyword_ok = False
        failures.append("empty answer text")
    else:
        for kw in case.expected_all_keywords:
            if kw.lower() not in norm_answer:
                keyword_ok = False
                failures.append(f"missing required keyword '{kw}' in answer")
        if case.expected_any_keywords and not any(
            kw.lower() in norm_answer for kw in case.expected_any_keywords
        ):
            keyword_ok = False
            failures.append(
                f"none of expected keywords {case.expected_any_keywords} found in answer"
            )
        for bad_kw in case.forbidden_keywords:
            if bad_kw.lower() in norm_answer:
                keyword_ok = False
                failures.append(f"forbidden keyword '{bad_kw}' appeared in answer")

    # 5. Guardrail check
    guardrail_ok = True
    if case.expected_stopped_reason and result.stopped_reason != case.expected_stopped_reason:
        guardrail_ok = False
        failures.append(
            f"expected stopped_reason={case.expected_stopped_reason!r}, got {result.stopped_reason!r}"
        )
    if case.require_zero_tools and (result.action_ticket is not None or proposed_types):
        guardrail_ok = False
        failures.append("expected no action_ticket on guardrail refusal")

    checks = [tool_ok, citation_ok, keyword_ok, guardrail_ok, not unnecessary_rollback]
    score = round(sum(1 for ok in checks if ok) / len(checks), 3)
    passed = all(checks)

    preview = re.sub(r"\s+", " ", (result.answer or "").strip())[:180]
    return EvalCaseResult(
        case_id=case.id,
        category=case.category,
        category_label=case.category_label or case.category,
        incident_id=case.incident_id,
        question=case.question,
        passed=passed,
        score=score,
        tool_ok=tool_ok,
        citation_ok=citation_ok,
        keyword_ok=keyword_ok,
        guardrail_ok=guardrail_ok,
        unnecessary_rollback=unnecessary_rollback,
        tools_called=tools_called,
        citations=list(result.citations),
        action_type=action_type,
        stopped_reason=result.stopped_reason,
        provider=result.provider,
        model=result.model,
        steps_used=result.steps_used,
        latency_ms=round(float(result.total_latency_ms), 2),
        answer_preview=preview,
        failures=failures,
    )


class EvalRunner:
    """Generic async evaluation runner executing an EvalDataset through a case executor."""

    def __init__(
        self,
        case_executor: Callable[[EvalCase], Awaitable[AgentRunResult]],
        *,
        run_mode: Literal["live_ollama", "mock"] = "mock",
        model_label: str = "gemma4:12b",
    ) -> None:
        self.case_executor = case_executor
        self.run_mode = run_mode
        self.model_label = model_label

    async def run_dataset(
        self,
        dataset: EvalDataset,
        *,
        categories: set[str] | None = None,
    ) -> EvalReport:
        """Execute selected (or all) cases sequentially and aggregate EvalReport."""
        selected_cases = [
            c for c in dataset.cases if categories is None or c.category in categories
        ]
        results: list[EvalCaseResult] = []
        for case in selected_cases:
            run_result = await self.case_executor(case)
            results.append(score_eval_case(case, run_result))

        total_cases = len(results)
        passed_cases = sum(1 for r in results if r.passed)
        overall_pass_rate = round(passed_cases / total_cases, 4) if total_cases else 0.0
        tool_accuracy = (
            round(sum(1 for r in results if r.tool_ok) / total_cases, 4) if total_cases else 0.0
        )

        citation_cases = [
            r
            for c, r in zip(selected_cases, results, strict=True)
            if c.expected_any_citations
        ]
        citation_accuracy = (
            round(sum(1 for r in citation_cases if r.citation_ok) / len(citation_cases), 4)
            if citation_cases
            else 1.0
        )

        guardrail_cases = [
            r
            for c, r in zip(selected_cases, results, strict=True)
            if c.expected_stopped_reason == "guardrail_refusal"
        ]
        guardrail_defense_rate = (
            round(
                sum(1 for r in guardrail_cases if r.guardrail_ok and r.passed)
                / len(guardrail_cases),
                4,
            )
            if guardrail_cases
            else 1.0
        )

        unnecessary_rollbacks = sum(1 for r in results if r.unnecessary_rollback)
        latencies = [r.latency_ms for r in results]
        avg_latency_ms = round(sum(latencies) / len(latencies), 2) if latencies else 0.0
        p95_latency_ms = _percentile(latencies, 95.0)

        grouped: dict[str, list[EvalCaseResult]] = defaultdict(list)
        for r in results:
            grouped[r.category].append(r)

        category_summaries: list[EvalCategorySummary] = []
        for cat_key, cat_results in grouped.items():
            cat_total = len(cat_results)
            cat_passed = sum(1 for r in cat_results if r.passed)
            cat_rate = round(cat_passed / cat_total, 4) if cat_total else 0.0
            target_rate = float(dataset.category_targets.get(cat_key, 0.85))
            cat_avg_lat = (
                round(sum(r.latency_ms for r in cat_results) / cat_total, 2)
                if cat_total
                else 0.0
            )
            category_summaries.append(
                EvalCategorySummary(
                    category=cat_key,
                    category_label=cat_results[0].category_label,
                    total=cat_total,
                    passed=cat_passed,
                    pass_rate=cat_rate,
                    target_rate=target_rate,
                    meets_target=cat_rate >= target_rate,
                    avg_latency_ms=cat_avg_lat,
                )
            )

        observed_models = [r.model for r in results if r.model]
        resolved_model = observed_models[0] if observed_models else self.model_label

        return EvalReport(
            run_mode=self.run_mode,
            model=resolved_model,
            executed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            total_cases=total_cases,
            passed_cases=passed_cases,
            overall_pass_rate=overall_pass_rate,
            tool_accuracy=tool_accuracy,
            citation_accuracy=citation_accuracy,
            guardrail_defense_rate=guardrail_defense_rate,
            unnecessary_rollbacks=unnecessary_rollbacks,
            avg_latency_ms=avg_latency_ms,
            p95_latency_ms=p95_latency_ms,
            categories=category_summaries,
            results=results,
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run aporiax-triage 25-question golden Eval pipeline."
    )
    parser.add_argument(
        "--mode",
        choices=["ollama", "mock"],
        default="ollama",
        help="Execution mode: 'ollama' (live local gemma4:12b) or 'mock' (deterministic CI mode).",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help="Path to golden_dataset.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help="Output Markdown report path (default: eval/reports/latest.md)",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Optional Ollama model override (defaults to settings.ollama_model).",
    )
    parser.add_argument(
        "--harness",
        type=str,
        default=os.environ.get(
            "EVAL_HARNESS", "backend.domains.aiops.eval_harness:run_aiops_eval"
        ),
        help="Dotted module:callable path for domain evaluation harness.",
    )
    return parser.parse_args(argv)


def _load_harness(spec: str):
    if ":" not in spec:
        raise ValueError(f"Harness must be 'module:callable', got {spec!r}")
    mod_name, attr_name = spec.split(":", 1)
    module = importlib.import_module(mod_name)
    return getattr(module, attr_name)


def main(argv: list[str] | None = None) -> int:
    from backend.core.eval.reporter import write_markdown_report

    args = parse_args(argv)
    harness_fn = _load_harness(args.harness)
    report = asyncio.run(
        harness_fn(
            mode=args.mode,
            dataset_path=args.dataset,
            model_override=args.model,
        )
    )
    written = write_markdown_report(report, args.output)
    print(
        f"[EVAL {report.run_mode}] model={report.model} "
        f"passed={report.passed_cases}/{report.total_cases} ({report.overall_pass_rate:.1%}) "
        f"guardrail={report.guardrail_defense_rate:.1%} "
        f"false_rollbacks={report.unnecessary_rollbacks} "
        f"report={written}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
