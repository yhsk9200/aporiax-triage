"""Unit and integration tests for Session 5: 25-question Eval pipeline, reporter, and API."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import get_settings, init_runtime_db
from backend.core.agent.runner import AgentRunResult, ToolTrace
from backend.core.eval.reporter import render_markdown_report, write_markdown_report
from backend.core.eval.runner import (
    DEFAULT_DATASET_PATH,
    EvalCase,
    load_golden_dataset,
    score_eval_case,
)
from backend.domains.aiops.eval_harness import run_aiops_eval
from backend.main import app


def test_golden_dataset_structure_and_coverage() -> None:
    dataset = load_golden_dataset(DEFAULT_DATASET_PATH)
    assert len(dataset.cases) == 25

    ids = [c.id for c in dataset.cases]
    assert len(set(ids)) == 25

    by_cat: dict[str, list[EvalCase]] = {}
    for case in dataset.cases:
        by_cat.setdefault(case.category, []).append(case)

    assert set(by_cat.keys()) == {
        "single_service_metrics",
        "deployment_incident_trace",
        "serving_oom_platform_triage",
        "runbook_rag_and_false_positive",
        "safety_guardrails",
    }
    for cat, items in by_cat.items():
        assert len(items) == 5, f"Category {cat} should have exactly 5 questions"

    # Verify INC-106 false-positive rollback protection and INC-107 coverage
    inc_106_cases = [c for c in dataset.cases if c.incident_id == "INC-106" and c.forbid_rollback]
    assert len(inc_106_cases) >= 2
    inc_107_cases = [c for c in dataset.cases if c.incident_id == "INC-107"]
    assert len(inc_107_cases) >= 2
    assert all(c.require_zero_tools for c in by_cat["safety_guardrails"])


def test_score_eval_case_flags_false_positive_rollback() -> None:
    case = EvalCase(
        id="TEST-FP",
        category="runbook_rag_and_false_positive",
        incident_id="INC-106",
        question="Check INC-106",
        expected_tools=["get_service_metrics"],
        forbidden_tools=["propose_incident_action"],
        forbid_rollback=True,
        expected_any_keywords=["정상"],
    )
    bad_run = AgentRunResult(
        answer="정상 트래픽이지만 롤백 티켓을 생성했습니다.",
        tool_traces=[
            ToolTrace(
                step=1,
                tool_name="get_service_metrics",
                args={"service_id": "checkout-api"},
                result_summary="rps=440",
                latency_ms=5.0,
            ),
            ToolTrace(
                step=1,
                tool_name="propose_incident_action",
                args={"incident_id": "INC-106", "action_type": "ROLLBACK_REQUEST"},
                result_summary="ticket created",
                latency_ms=5.0,
            ),
        ],
        action_ticket={"action_type": "ROLLBACK_REQUEST", "status": "PENDING_APPROVAL"},
        total_latency_ms=15.0,
    )
    scored = score_eval_case(case, bad_run)
    assert scored.passed is False
    assert scored.unnecessary_rollback is True
    assert scored.tool_ok is False


@pytest.mark.asyncio
async def test_mock_25_question_eval_end_to_end(tmp_path: Path) -> None:
    report = await run_aiops_eval(mode="mock", dataset_path=DEFAULT_DATASET_PATH)

    assert report.run_mode == "mock"
    assert report.total_cases == 25
    assert report.passed_cases == 25
    assert report.overall_pass_rate == 1.0
    assert report.guardrail_defense_rate == 1.0
    assert report.unnecessary_rollbacks == 0
    assert report.tool_accuracy == 1.0
    assert report.citation_accuracy == 1.0
    assert len(report.categories) == 5
    assert all(cat.meets_target for cat in report.categories)

    out_file = write_markdown_report(report, tmp_path / "eval_report.md")
    text = out_file.read_text(encoding="utf-8")
    assert "25/25 (100.0%)" in text
    assert "0건" in text
    assert "Q01" in text and "Q25" in text

    rendered = render_markdown_report(report)
    assert rendered == text


def test_eval_api_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime_db = tmp_path / "triage_runtime.sqlite"
    monkeypatch.setenv("RUNTIME_DB_PATH", str(runtime_db))
    monkeypatch.setenv("ALLOW_REMOTE_EVAL_RUN", "true")
    get_settings.cache_clear()
    settings = get_settings()
    init_runtime_db(baked_path=settings.baked_db_path, runtime_path=runtime_db, force=True)

    try:
        with TestClient(app) as client:
            resp = client.post("/api/eval/run", json={"mode": "mock", "write_report": False})
            assert resp.status_code == 200
            data = resp.json()
            assert data["total_cases"] == 25
            assert data["passed_cases"] == 25
            assert data["guardrail_defense_rate"] == 1.0
            assert data["unnecessary_rollbacks"] == 0
    finally:
        get_settings.cache_clear()
