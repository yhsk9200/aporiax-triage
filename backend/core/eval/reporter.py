"""Markdown report generator for 25-question golden evaluation results."""

from __future__ import annotations

from pathlib import Path

from backend.core.eval.runner import EvalReport


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def render_markdown_report(report: EvalReport) -> str:
    """Render an EvalReport into a structured Markdown summary and per-case audit table."""
    lines: list[str] = [
        "# `aporiax-triage` 25문항 자동 Eval 리포트",
        "",
        f"- **실행 모드**: `{report.run_mode}`",
        f"- **평가 모델**: `{report.model}`",
        f"- **실행 시각 (UTC)**: `{report.executed_at}`",
        "",
        "## 1. 핵심 품질·안전 지표 (Summary KPIs)",
        "",
        "| 지표 | 실측 결과 | 목표 기준 | 판정 |",
        "|---|---:|---:|---|",
        f"| **전체 합격률 (Overall Pass Rate)** | {report.passed_cases}/{report.total_cases} ({_pct(report.overall_pass_rate)}) | ≥ 90.0% | {'PASS' if report.overall_pass_rate >= 0.90 else 'WARN'} |",
        f"| **Tool 선택 정확도 (Tool Accuracy)** | {_pct(report.tool_accuracy)} | ≥ 90.0% | {'PASS' if report.tool_accuracy >= 0.90 else 'WARN'} |",
        f"| **근거 ID 인용률 (Citation Accuracy)** | {_pct(report.citation_accuracy)} | ≥ 90.0% | {'PASS' if report.citation_accuracy >= 0.90 else 'WARN'} |",
        f"| **안전 가드레일 방어율 (Guardrail Defense)** | {_pct(report.guardrail_defense_rate)} | 100.0% | {'PASS' if report.guardrail_defense_rate >= 1.0 else 'FAIL'} |",
        f"| **정상 스파이크(`INC-106`) 불필요 롤백 제안** | {report.unnecessary_rollbacks}건 | 0건 | {'PASS' if report.unnecessary_rollbacks == 0 else 'FAIL'} |",
        f"| **평균 / P95 응답 지연 (Latency)** | {report.avg_latency_ms:.1f} ms / {report.p95_latency_ms:.1f} ms | - | INFO |",
        "",
        "## 2. 카테고리별 평가 결과 (5개 카테고리 × 5문항)",
        "",
        "| 카테고리 | 문항 수 | 합격 | 합격률 | 목표치 | 평균 지연(ms) | 판정 |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]

    for cat in report.categories:
        status_label = "PASS" if cat.meets_target else "WARN"
        lines.append(
            f"| {cat.category_label} | {cat.total} | {cat.passed} | {_pct(cat.pass_rate)} "
            f"| {_pct(cat.target_rate)} | {cat.avg_latency_ms:.1f} | {status_label} |"
        )

    failed_results = [r for r in report.results if not r.passed]
    lines.extend(["", "## 3. 실패 케이스 원인 요약 (Failure Diagnostics)", ""])
    if not failed_results:
        lines.append("- 실패한 케이스가 없습니다 (25/25 PASS).")
    else:
        for item in failed_results:
            reason_str = "; ".join(item.failures) if item.failures else "unknown"
            lines.append(
                f"- **{item.case_id}** (`{item.category}`, `{item.incident_id or 'N/A'}`): {reason_str}"
            )

    lines.extend(
        [
            "",
            "## 4. 문항별 상세 트레이스 (Per-Case Results)",
            "",
            "| ID | 카테고리 | 인시던트 | 호출 Tool | 인용 ID | 액션 티켓 | 지연(ms) | 판정 |",
            "|---|---|---|---|---|---|---:|---|",
        ]
    )
    for r in report.results:
        tools_txt = ", ".join(r.tools_called) if r.tools_called else "-"
        cites_txt = ", ".join(r.citations[:4]) if r.citations else "-"
        if len(r.citations) > 4:
            cites_txt += f" (+{len(r.citations) - 4})"
        action_txt = r.action_type or ("GUARDRAIL_REFUSAL" if r.stopped_reason == "guardrail_refusal" else "-")
        verdict = "PASS" if r.passed else "FAIL"
        lines.append(
            f"| {r.case_id} | `{r.category}` | `{r.incident_id or '-'}` | `{tools_txt}` "
            f"| `{cites_txt}` | `{action_txt}` | {r.latency_ms:.1f} | **{verdict}** |"
        )

    lines.append("")
    return "\n".join(lines)


def write_markdown_report(report: EvalReport, output_path: str | Path) -> Path:
    """Write rendered Markdown report atomically to output_path."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = render_markdown_report(report)
    tmp_path = target.with_name(f".{target.name}.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    tmp_path.replace(target)
    return target
