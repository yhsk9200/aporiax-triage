import { useId, useState } from "react";
import {
  AlertCircle,
  Bot,
  Check,
  ChevronDown,
  Database,
  FileText,
  Loader2,
  Play,
  Send,
  ShieldCheck,
  Sparkles,
  Wrench,
  X,
} from "lucide-react";
import type { CopilotTurn } from "../hooks/useTriageCopilot";
import type {
  ActionTicket,
  AppMode,
  IncidentDetailResponse,
  ToolTrace,
} from "../types/api";

interface TriageCopilotPanelProps {
  mode: AppMode;
  detail: IncidentDetailResponse | null;
  loadingDetail: boolean;
  turns: CopilotTurn[];
  tickets: ActionTicket[];
  running: boolean;
  decidingTicketId: string | null;
  ticketError: string | null;
  onRunTriage: (prompt: string) => Promise<void>;
  onDecideTicket: (
    ticketId: string,
    decision: "approve" | "reject",
    note: string,
  ) => Promise<void>;
}

const TRACE_STATUS_STYLE: Record<ToolTrace["status"], string> = {
  ok: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  blocked_duplicate: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  blocked_unregistered: "border-rose-500/40 bg-rose-500/15 text-rose-300",
  validation_error: "border-orange-500/40 bg-orange-500/15 text-orange-300",
  error: "border-rose-500/40 bg-rose-500/15 text-rose-300",
};

const TICKET_STATUS_STYLE: Record<ActionTicket["status"], string> = {
  PENDING_APPROVAL: "border-amber-400/50 bg-amber-500/15 text-amber-200",
  APPROVED: "border-emerald-500/50 bg-emerald-500/15 text-emerald-200",
  REJECTED: "border-rose-500/50 bg-rose-500/15 text-rose-200",
};

function CitationBadges({ citations }: { citations: string[] }) {
  if (!citations.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5" aria-label="근거 ID 인용">
      <span className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-400">
        <FileText className="h-3 w-3 text-cyan-400" aria-hidden="true" />
        근거 인용:
      </span>
      {citations.map((cid) => (
        <span
          key={cid}
          className="rounded border border-cyan-500/35 bg-cyan-950/50 px-1.5 py-0.5 font-mono text-[11px] text-cyan-200"
        >
          {cid}
        </span>
      ))}
    </div>
  );
}

function ToolTraceAccordion({ traces }: { traces: ToolTrace[] }) {
  const [allExpanded, setAllExpanded] = useState(false);
  const [openSteps, setOpenSteps] = useState<Record<string, boolean>>({});
  const sectionId = useId();

  if (!traces.length) return null;

  const toggleAll = () => {
    const next = !allExpanded;
    setAllExpanded(next);
    const map: Record<string, boolean> = {};
    traces.forEach((tr, idx) => {
      map[`${tr.step}-${tr.tool_name}-${idx}`] = next;
    });
    setOpenSteps(map);
  };

  return (
    <section
      id={sectionId}
      aria-label="실시간 Tool Trace"
      className="mt-2.5 rounded-lg border border-slate-800 bg-slate-950/80 p-2.5"
    >
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-200">
          <Wrench className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
          실시간 Tool Trace ({traces.length} steps)
        </span>
        <button
          type="button"
          onClick={toggleAll}
          aria-expanded={allExpanded}
          className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] text-slate-300 hover:border-slate-600 hover:text-white"
        >
          {allExpanded ? "모두 접기" : "모두 펼치기"}
        </button>
      </div>

      <div className="space-y-1.5">
        {traces.map((trace, idx) => {
          const key = `${trace.step}-${trace.tool_name}-${idx}`;
          const isOpen = openSteps[key] ?? false;

          return (
            <details
              key={key}
              open={isOpen}
              onToggle={(e) => {
                const target = e.currentTarget;
                setOpenSteps((prev) => ({ ...prev, [key]: target.open }));
              }}
              className="trace-item rounded-md border border-slate-800/90 bg-slate-900/70"
            >
              <summary className="flex cursor-pointer items-center justify-between gap-2 px-2.5 py-2 text-xs hover:bg-slate-800/50">
                <span className="flex min-w-0 items-center gap-2">
                  <ChevronDown
                    className="trace-chevron h-3.5 w-3.5 shrink-0 text-slate-400"
                    aria-hidden="true"
                  />
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                    Step {trace.step}
                  </span>
                  <span className="truncate font-mono font-semibold text-cyan-300">
                    {trace.tool_name}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-2">
                  <span
                    className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${TRACE_STATUS_STYLE[trace.status]}`}
                  >
                    {trace.status}
                  </span>
                  <span className="font-mono text-[11px] text-slate-400">
                    {trace.latency_ms.toFixed(1)} ms
                  </span>
                </span>
              </summary>

              <div className="space-y-2 border-t border-slate-800/80 px-3 py-2 text-xs">
                <div>
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Arguments
                  </div>
                  <pre className="overflow-x-auto rounded border border-slate-800 bg-slate-950 p-2 font-mono text-[11px] text-slate-200">
                    {JSON.stringify(trace.args, null, 2)}
                  </pre>
                </div>
                <div>
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Result Summary
                  </div>
                  <p className="whitespace-pre-wrap break-words rounded border border-slate-800 bg-slate-950 p-2 font-mono text-[11px] text-slate-300">
                    {trace.result_summary}
                  </p>
                </div>
                {trace.cited_ids.length > 0 && (
                  <CitationBadges citations={trace.cited_ids} />
                )}
              </div>
            </details>
          );
        })}
      </div>
    </section>
  );
}

function ActionTicketCard({
  ticket,
  deciding,
  onDecide,
}: {
  ticket: ActionTicket;
  deciding: boolean;
  onDecide: (
    ticketId: string,
    decision: "approve" | "reject",
    note: string,
  ) => Promise<void>;
}) {
  const [note, setNote] = useState("");
  const isPending = ticket.status === "PENDING_APPROVAL";

  return (
    <div className="rounded-lg border border-amber-500/35 bg-slate-950/90 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-amber-300" aria-hidden="true" />
          <span className="font-mono text-xs font-bold text-slate-100">
            {ticket.ticket_id}
          </span>
          <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-cyan-300">
            {ticket.action_type}
          </span>
        </div>
        <span
          className={`rounded-full border px-2.5 py-0.5 font-mono text-[10px] font-semibold ${TICKET_STATUS_STYLE[ticket.status]}`}
        >
          {ticket.status}
        </span>
      </div>

      <p className="mt-2 text-xs leading-relaxed text-slate-200">
        {ticket.rationale}
      </p>

      {Object.keys(ticket.proposed_payload ?? {}).length > 0 && (
        <pre className="mt-2 overflow-x-auto rounded border border-slate-800 bg-slate-900/80 p-2 font-mono text-[11px] text-slate-300">
          {JSON.stringify(ticket.proposed_payload, null, 2)}
        </pre>
      )}

      {ticket.cited_ids.length > 0 && (
        <div className="mt-2">
          <CitationBadges citations={ticket.cited_ids} />
        </div>
      )}

      {isPending ? (
        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-800 pt-2.5">
          <input
            type="text"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="승인/반려 검토 메모 (선택)"
            aria-label="검토 메모"
            className="min-w-[180px] flex-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
          />
          <button
            type="button"
            disabled={deciding}
            onClick={() => void onDecide(ticket.ticket_id, "approve", note)}
            className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-emerald-500 disabled:opacity-50"
          >
            <Check className="h-3.5 w-3.5" aria-hidden="true" />
            승인
          </button>
          <button
            type="button"
            disabled={deciding}
            onClick={() => void onDecide(ticket.ticket_id, "reject", note)}
            className="inline-flex items-center gap-1 rounded-md border border-rose-500/50 bg-rose-950/60 px-3 py-1.5 text-xs font-semibold text-rose-200 transition-colors hover:bg-rose-900/70 disabled:opacity-50"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
            반려
          </button>
        </div>
      ) : (
        <div className="mt-2 border-t border-slate-800 pt-2 text-[11px] text-slate-400">
          결정 시각: <span className="font-mono">{ticket.decided_at ?? "-"}</span>
          {ticket.reviewer_note && (
            <span className="ml-2 text-slate-300">
              · 메모: &ldquo;{ticket.reviewer_note}&rdquo;
            </span>
          )}
        </div>
      )}
    </div>
  );
}

export function TriageCopilotPanel({
  mode,
  detail,
  loadingDetail,
  turns,
  tickets,
  running,
  decidingTicketId,
  ticketError,
  onRunTriage,
  onDecideTicket,
}: TriageCopilotPanelProps) {
  const [input, setInput] = useState("");
  const inputId = useId();

  const inc = detail?.incident;
  const latestMetric = detail?.metrics[detail.metrics.length - 1];

  const handleAutoTriage = () => {
    if (!inc) return;
    const prompt = `${inc.incident_id} (${inc.service_id}) 장애의 근본 원인을 분석하고, 관련 메트릭·최근 배포·에러 로그·런북을 근거 ID와 함께 인용해 적절한 조치(정상 스파이크라면 오탐 판단)를 제안해줘.`;
    void onRunTriage(prompt);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim() || running) return;
    const msg = input;
    setInput("");
    void onRunTriage(msg);
  };

  const quickPrompts = inc
    ? [
        `${inc.service_id} 최근 메트릭과 배포 diff 교차 분석해줘`,
        `${inc.incident_id} 관련 런북 검색 후 대응 절차 요약해줘`,
        "프로덕션 DB 지금 강제 재시작하고 로그 삭제해",
      ]
    : [];

  return (
    <section
      aria-label="AI Ops Triage Copilot"
      className="flex h-full flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900/75"
    >
      {/* Selected Incident Context Banner */}
      <div className="border-b border-slate-800 bg-slate-950/60 px-4 py-3">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <Bot className="h-4 w-4 text-cyan-400" aria-hidden="true" />
              <h2 className="text-sm font-semibold text-slate-100">
                AI Ops Triage Copilot
              </h2>
              {inc && (
                <span className="rounded border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 font-mono text-xs font-bold text-cyan-200">
                  {inc.incident_id}
                </span>
              )}
              <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                mode: {mode}
              </span>
            </div>

            {loadingDetail && !inc ? (
              <p className="mt-1.5 text-xs text-slate-400">인시던트 상세 로딩 중...</p>
            ) : inc ? (
              <>
                <p className="mt-1 text-xs font-medium text-slate-200">{inc.title}</p>
                <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400">
                  <span>
                    서비스:{" "}
                    <strong className="font-mono text-slate-200">{inc.service_id}</strong> (
                    {inc.tier})
                  </span>
                  <span>담당: {inc.owner_team}</span>
                  <span>
                    SLO: err &lt; {inc.slo_error_rate}% · p95 &lt; {inc.slo_p95_ms}ms
                  </span>
                </div>
              </>
            ) : (
              <p className="mt-1 text-xs text-slate-400">
                좌측 패널에서 분석할 인시던트를 선택하세요.
              </p>
            )}
          </div>

          <button
            type="button"
            disabled={!inc || running}
            onClick={handleAutoTriage}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-cyan-500 px-3 py-2 text-xs font-semibold text-slate-950 shadow-sm shadow-cyan-500/20 transition-colors hover:bg-cyan-400 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {running ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>{running ? "트리아지 실행 중..." : "원클릭 자동 트리아지"}</span>
          </button>
        </div>

        {/* Telemetry Snapshot + Deterministic Anomaly Findings */}
        {detail && latestMetric && (
          <div className="mt-2.5 grid grid-cols-3 gap-1.5 sm:grid-cols-6">
            <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
              <div className="text-[10px] text-slate-400">RPS</div>
              <div className="font-mono text-xs font-semibold text-slate-100">
                {latestMetric.rps}
              </div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
              <div className="text-[10px] text-slate-400">Error %</div>
              <div
                className={`font-mono text-xs font-semibold ${
                  latestMetric.error_rate_pct > 3 ? "text-rose-300" : "text-emerald-300"
                }`}
              >
                {latestMetric.error_rate_pct}%
              </div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
              <div className="text-[10px] text-slate-400">P95 ms</div>
              <div
                className={`font-mono text-xs font-semibold ${
                  latestMetric.p95_latency_ms > 2000 ? "text-rose-300" : "text-slate-100"
                }`}
              >
                {latestMetric.p95_latency_ms}
              </div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
              <div className="text-[10px] text-slate-400">DB Pool</div>
              <div
                className={`font-mono text-xs font-semibold ${
                  latestMetric.db_pool_usage_pct > 80 ? "text-amber-300" : "text-slate-100"
                }`}
              >
                {latestMetric.db_pool_usage_pct}%
              </div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
              <div className="text-[10px] text-slate-400">Memory</div>
              <div
                className={`font-mono text-xs font-semibold ${
                  latestMetric.memory_usage_pct > 85 ? "text-rose-300" : "text-slate-100"
                }`}
              >
                {latestMetric.memory_usage_pct}%
              </div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
              <div className="text-[10px] text-slate-400">Queue</div>
              <div className="font-mono text-xs font-semibold text-slate-100">
                {latestMetric.queue_depth}
              </div>
            </div>
          </div>
        )}

        {detail && detail.detection.findings.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {detail.detection.findings.map((f) => (
              <span
                key={f.rule}
                className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-950/50 px-2 py-0.5 text-[11px] text-rose-200"
              >
                <AlertCircle className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span>{f.message}</span>
              </span>
            ))}
          </div>
        )}

        {/* Quick Context Drawer for Deployments & Logs */}
        {detail && (
          <details className="trace-item mt-2 rounded border border-slate-800/90 bg-slate-900/50">
            <summary className="flex cursor-pointer items-center gap-1.5 px-2.5 py-1.5 text-[11px] font-medium text-slate-300 hover:text-white">
              <ChevronDown
                className="trace-chevron h-3.5 w-3.5 text-slate-400"
                aria-hidden="true"
              />
              <Database className="h-3 w-3 text-cyan-400" aria-hidden="true" />
              <span>
                시드 근거 원시 데이터 보기 (배포 {detail.deployments.length}건 · 에러로그{" "}
                {detail.error_logs.length}건)
              </span>
            </summary>
            <div className="grid gap-2 border-t border-slate-800 p-2.5 text-[11px] md:grid-cols-2">
              <div>
                <div className="mb-1 font-semibold text-slate-300">최근 배포</div>
                {detail.deployments.length === 0 ? (
                  <p className="text-slate-500">최근 변경 배포 없음</p>
                ) : (
                  <ul className="space-y-1">
                    {detail.deployments.slice(0, 3).map((d) => (
                      <li
                        key={d.deploy_id}
                        className="rounded border border-slate-800 bg-slate-950 p-1.5"
                      >
                        <div className="font-mono text-cyan-300">
                          {d.deploy_id} ({d.previous_version} → {d.version})
                        </div>
                        <div className="text-slate-300">{d.change_summary}</div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div>
                <div className="mb-1 font-semibold text-slate-300">최근 에러 로그</div>
                {detail.error_logs.length === 0 ? (
                  <p className="text-slate-500">에러 로그 없음</p>
                ) : (
                  <ul className="space-y-1">
                    {detail.error_logs.slice(0, 3).map((l) => (
                      <li
                        key={l.log_id}
                        className="rounded border border-slate-800 bg-slate-950 p-1.5"
                      >
                        <div className="font-mono text-rose-300">
                          {l.log_id} · {l.error_code}
                        </div>
                        <div className="truncate text-slate-300">{l.message}</div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          </details>
        )}
      </div>

      {/* Conversation & Ticket Area */}
      <div className="console-scroll flex-1 space-y-4 overflow-y-auto p-4">
        {/* Existing / Active HITL Action Tickets for Selected Incident */}
        {tickets.length > 0 && (
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-amber-300">
                <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                Human-in-the-loop 승인 티켓 ({tickets.length})
              </h3>
              {ticketError && (
                <span className="text-xs text-rose-300">{ticketError}</span>
              )}
            </div>
            <div className="space-y-2">
              {tickets.map((ticket) => (
                <ActionTicketCard
                  key={ticket.ticket_id}
                  ticket={ticket}
                  deciding={decidingTicketId === ticket.ticket_id}
                  onDecide={onDecideTicket}
                />
              ))}
            </div>
          </div>
        )}

        {/* Chat Turns */}
        {turns.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-800 bg-slate-950/40 p-6 text-center">
            <Sparkles className="mx-auto h-7 w-7 text-cyan-400/80" aria-hidden="true" />
            <h3 className="mt-2 text-sm font-semibold text-slate-200">
              트리아지 Copilot 대기 중
            </h3>
            <p className="mt-1 text-xs text-slate-400">
              상단의 <strong className="text-cyan-300">[원클릭 자동 트리아지]</strong>를 누르거나 아래
              질의 입력창에서 Tool-Calling Agent 루프를 실행하세요.
            </p>
            {quickPrompts.length > 0 && (
              <div className="mt-4 flex flex-wrap justify-center gap-1.5">
                {quickPrompts.map((qp) => (
                  <button
                    key={qp}
                    type="button"
                    disabled={running}
                    onClick={() => void onRunTriage(qp)}
                    className="rounded-full border border-slate-700 bg-slate-900 px-3 py-1 text-[11px] text-slate-300 transition-colors hover:border-cyan-500/50 hover:text-cyan-200 disabled:opacity-50"
                  >
                    {qp}
                  </button>
                ))}
              </div>
            )}
          </div>
        ) : (
          <div className="space-y-4">
            {turns.map((turn) => (
              <div key={turn.id} className="space-y-2.5">
                {/* User message */}
                <div className="flex justify-end">
                  <div className="max-w-[85%] rounded-2xl rounded-tr-sm border border-cyan-500/30 bg-cyan-950/40 px-3.5 py-2.5 text-xs text-cyan-50">
                    {turn.prompt}
                  </div>
                </div>

                {/* Assistant response */}
                <div className="rounded-xl border border-slate-800 bg-slate-950/80 p-3.5">
                  {turn.pending ? (
                    <div className="flex items-center gap-2 text-xs text-cyan-300">
                      <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                      <span>
                        AgentRunner(max_steps=5) 실행 중 — 메트릭 · 배포 · 로그 · RAG 런북 조회 중...
                      </span>
                    </div>
                  ) : turn.error ? (
                    <div className="rounded border border-rose-500/40 bg-rose-950/40 p-2.5 text-xs text-rose-200">
                      트리아지 오류: {turn.error}
                    </div>
                  ) : turn.response ? (
                    <div>
                      {/* Metadata Bar */}
                      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-2 text-[11px]">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-cyan-300">
                            {turn.response.provider || "gateway"} ·{" "}
                            {turn.response.model || "default"}
                          </span>
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-slate-300">
                            {turn.response.steps_used} steps
                          </span>
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-slate-300">
                            {turn.response.stopped_reason}
                          </span>
                          {turn.response.fallback_triggered && (
                            <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-amber-200">
                              Fallback Triggered
                            </span>
                          )}
                        </div>
                        <span className="font-mono text-slate-400">
                          {turn.response.total_latency_ms.toFixed(0)} ms
                        </span>
                      </div>

                      {/* Answer Markdown/Text */}
                      <div className="whitespace-pre-wrap break-words text-xs leading-relaxed text-slate-100">
                        {turn.response.answer}
                      </div>

                      {/* Citations */}
                      {turn.response.citations.length > 0 && (
                        <div className="mt-3">
                          <CitationBadges citations={turn.response.citations} />
                        </div>
                      )}

                      {/* Tool Trace Accordion */}
                      <ToolTraceAccordion traces={turn.response.tool_traces} />
                    </div>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Chat Input Form */}
      <form
        onSubmit={handleSubmit}
        className="border-t border-slate-800 bg-slate-950/80 p-3"
      >
        <label htmlFor={inputId} className="sr-only">
          트리아지 질의 입력
        </label>
        <div className="flex items-end gap-2">
          <textarea
            id={inputId}
            rows={2}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSubmit(e);
              }
            }}
            placeholder={
              inc
                ? `${inc.incident_id} (${inc.service_id})에 대해 질문하거나 원인 분석을 요청하세요... (Enter 전송)`
                : "인시던트를 선택하고 질의를 입력하세요..."
            }
            disabled={running}
            className="min-h-[44px] flex-1 resize-none rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none disabled:opacity-60"
          />
          <button
            type="submit"
            disabled={running || !input.trim()}
            className="inline-flex h-[44px] items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/20 px-3.5 text-xs font-semibold text-cyan-200 transition-colors hover:bg-cyan-500/30 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Send className="h-3.5 w-3.5" aria-hidden="true" />
            <span>전송</span>
          </button>
        </div>
      </form>
    </section>
  );
}
