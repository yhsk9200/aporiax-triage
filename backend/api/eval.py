"""FastAPI router exposing golden evaluation reports and deterministic eval execution."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.config import get_settings
from backend.core.eval.reporter import write_markdown_report
from backend.core.eval.runner import DEFAULT_DATASET_PATH, DEFAULT_REPORT_PATH, EvalReport
from backend.domains.aiops.eval_harness import run_aiops_eval

router = APIRouter(prefix="/api/eval", tags=["eval"])


class EvalRunRequest(BaseModel):
    mode: Literal["mock", "ollama"] = "mock"
    write_report: bool = False


@router.get("/latest")
async def get_latest_eval_report() -> dict[str, str | bool]:
    """Return the latest saved Markdown evaluation report if present."""
    report_path = Path(DEFAULT_REPORT_PATH)
    if not report_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="No evaluation report found yet. Run the eval runner first.",
        )
    return {
        "exists": True,
        "path": str(report_path),
        "markdown": report_path.read_text(encoding="utf-8"),
    }


@router.post("/run", response_model=EvalReport)
async def trigger_eval_run(payload: EvalRunRequest) -> EvalReport:
    """Run the 25-question golden dataset in mock or live ollama mode."""
    if not get_settings().allow_remote_eval_run:
        raise HTTPException(
            status_code=403,
            detail="공개 환경에서는 원격 Eval 실행이 비활성화되어 있습니다. 저장된 리포트(/api/eval/latest)를 조회하세요.",
        )
    report = await run_aiops_eval(mode=payload.mode, dataset_path=DEFAULT_DATASET_PATH)
    if payload.write_report:
        write_markdown_report(report, DEFAULT_REPORT_PATH)
    return report
