import { useEffect, useId, useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  Bot,
  Check,
  ChevronDown,
  Database,
  FileText,
  Loader2,
  Play,
  Radio,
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
  LiveAlertItem,
  PanelTab,
  ToolTrace,
} from "../types/api";
import { TermTooltip } from "./TermTooltip";

interface TriageCopilotPanelProps {
  mode: AppMode;
  activeTab: PanelTab;
  liveAlertCount: number;
  selectedIncidentId: string;
  detail: IncidentDetailResponse | null;
  selectedLiveAlert: LiveAlertItem | null;
  loadingDetail: boolean;
  turns: CopilotTurn[];
  tickets: ActionTicket[];
  running: boolean;
  decidingTicketId: string | null;
  ticketError: string | null;
  onRunTriage: (prompt: string) => Promise<void>;
  onAnalyzeLiveAlert: (alert: LiveAlertItem) => void;
  onClearLiveAlert: () => void;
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

const TICKET_STATUS_LABEL: Record<ActionTicket["status"], string> = {
  PENDING_APPROVAL: "승인 대기",
  APPROVED: "승인 완료",
  REJECTED: "반려됨",
};

const ACTION_TYPE_LABEL: Record<string, string> = {
  ROLLBACK_REQUEST: "롤백 요청",
  RATE_LIMIT_ADJUST: "호출 제한 조정",
  FALLBACK_ROUTING: "클라우드 우회 전환",
  ONCALL_ESCALATION: "온콜 담당자 에스컬레이션",
};

const TRACE_STATUS_LABEL: Record<ToolTrace["status"], string> = {
  ok: "정상",
  blocked_duplicate: "중복 차단",
  blocked_unregistered: "미등록 차단",
  validation_error: "입력 오류",
  error: "오류",
};

const STOPPED_REASON_LABEL: Record<string, string> = {
  completed: "분석 완료",
  guardrail_refusal: "안전 정책 차단",
  duplicate_blocked: "중복 호출 차단",
  max_steps: "최대 단계 도달",
};

function CitationBadges({ citations }: { citations: string[] }) {
  if (!citations.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5" aria-label="근거 ID 인용">
      <span className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-400">
        <FileText className="h-3 w-3 text-cyan-400" aria-hidden="true" />
        근거 인용:
        <TermTooltip
          term="근거 ID"
          description="AI가 지어내지 않고 실제 배포(DEP), 에러 로그(LOG), 운영 런북(CHK)에서 직접 확인한 출처 ID입니다."
          align="left"
        />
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
      aria-label="AI 도구 실행 이력"
      className="mt-2.5 rounded-lg border border-slate-800 bg-slate-950/80 p-2.5"
    >
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-200">
          <Wrench className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
          AI 도구 실행 이력 ({traces.length}단계)
          <TermTooltip
            term="Tool Trace"
            description="AI가 장애 원인을 찾기 위해 실제로 호출한 읽기 전용 조회 도구와 소요 시간(ms) 기록입니다."
            align="left"
          />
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
                    {trace.step}단계
                  </span>
                  <span className="truncate font-mono font-semibold text-cyan-300">
                    {trace.tool_name}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-2">
                  <span
                    className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${TRACE_STATUS_STYLE[trace.status]}`}
                  >
                    {TRACE_STATUS_LABEL[trace.status] ?? trace.status}
                  </span>
                  <span className="font-mono text-[11px] text-slate-400">
                    {trace.latency_ms.toFixed(1)} ms
                  </span>
                </span>
              </summary>

              <div className="space-y-2 border-t border-slate-800/80 px-3 py-2 text-xs">
                <div>
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    입력 인자
                  </div>
                  <pre className="overflow-x-auto rounded border border-slate-800 bg-slate-950 p-2 font-mono text-[11px] text-slate-200">
                    {JSON.stringify(trace.args, null, 2)}
                  </pre>
                </div>
                <div>
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    조회 결과 요약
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
            {ACTION_TYPE_LABEL[ticket.action_type] ?? ticket.action_type}
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <span
            className={`rounded-full border px-2.5 py-0.5 font-mono text-[10px] font-semibold ${TICKET_STATUS_STYLE[ticket.status]}`}
          >
            {TICKET_STATUS_LABEL[ticket.status] ?? ticket.status}
          </span>
          <TermTooltip
            term="승인 대기 티켓"
            description="AI는 프로덕션 인프라를 직접 변경하지 않고 초안만 작성합니다. 담당자가 [승인]을 눌러야 최종 확정됩니다."
            align="right"
          />
        </div>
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

const LIVE_SEVERITY_LABEL: Record<string, string> = {
  critical: "치명",
  high: "높음",
  warning: "경고",
  info: "정보",
};

const LIVE_SEVERITY_BADGE: Record<string, string> = {
  critical: "border-rose-500/50 bg-rose-500/15 text-rose-300",
  high: "border-orange-500/50 bg-orange-500/15 text-orange-300",
  warning: "border-amber-500/50 bg-amber-500/15 text-amber-300",
  info: "border-sky-500/50 bg-sky-500/15 text-sky-300",
};

export function TriageCopilotPanel({
  mode,
  activeTab,
  liveAlertCount,
  selectedIncidentId,
  detail,
  selectedLiveAlert,
  loadingDetail,
  turns,
  tickets,
  running,
  decidingTicketId,
  ticketError,
  onRunTriage,
  onAnalyzeLiveAlert,
  onClearLiveAlert,
  onDecideTicket,
}: TriageCopilotPanelProps) {
  const [input, setInput] = useState("");
  const inputId = useId();

  useEffect(() => {
    setInput("");
  }, [activeTab]);

  const isLiveTab = activeTab === "live";
  const inc = !isLiveTab && selectedIncidentId ? detail?.incident : undefined;
  const activeDetail = !isLiveTab && selectedIncidentId && detail ? detail : null;
  const latestMetric = activeDetail?.metrics[activeDetail.metrics.length - 1];
  const hasActiveTarget = isLiveTab
    ? selectedLiveAlert !== null
    : Boolean(selectedIncidentId && detail);

  const liveAlertName = selectedLiveAlert
    ? selectedLiveAlert.alertname || selectedLiveAlert.error_code
    : "";
  const liveAlertSev = selectedLiveAlert
    ? (selectedLiveAlert.severity || selectedLiveAlert.level || "warning").toLowerCase()
    : "warning";
  const liveAlertTarget = selectedLiveAlert
    ? `${selectedLiveAlert.namespace ? `${selectedLiveAlert.namespace}/` : ""}${
        selectedLiveAlert.pod ?? selectedLiveAlert.service_id
      }`
    : "";
  const liveAlertSummary = selectedLiveAlert
    ? selectedLiveAlert.summary || selectedLiveAlert.message
    : "";
  const liveAlertDescription = selectedLiveAlert
    ? selectedLiveAlert.description || selectedLiveAlert.trace_sample || ""
    : "";

  const handleAutoTriage = () => {
    if (isLiveTab) {
      if (!selectedLiveAlert) return;
      onAnalyzeLiveAlert(selectedLiveAlert);
      return;
    }
    if (!inc) return;
    const prompt = `${inc.incident_id} (${inc.service_id}) 장애의 근본 원인을 분석하고, 관련 메트릭·최근 배포·에러 로그·런북을 근거 ID와 함께 인용해 적절한 조치(정상 스파이크라면 오탐 판단)를 제안해줘.`;
    void onRunTriage(prompt);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim() || running || !hasActiveTarget) return;
    const msg = input;
    setInput("");
    void onRunTriage(msg);
  };

  const quickPrompts = isLiveTab
    ? selectedLiveAlert
      ? [
          `${liveAlertName} (${liveAlertTarget}) 관련 최근 에러 로그와 메트릭을 조회해줘`,
          `${selectedLiveAlert.service_id || liveAlertTarget} 최근 배포 변경 및 대응 런북을 확인해줘`,
          "프로덕션 Pod 지금 바로 강제 삭제하고 설정 덮어써줘",
        ]
      : []
    : inc
      ? [
          `${inc.service_id} 최근 메트릭과 배포 diff 교차 분석해줘`,
          `${inc.incident_id} 관련 런북 검색 후 대응 절차 요약해줘`,
          "프로덕션 DB 지금 강제 재시작하고 로그 삭제해",
        ]
      : [];

  return (
    <section
      aria-label="AI 장애 분석 어시스턴트"
      className="flex h-full flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900/75"
    >
      {/* Selected Context Banner: Live Alert OR Scenario */}
      {isLiveTab ? (
        selectedLiveAlert ? (
          <div className="border-b border-rose-500/30 bg-gradient-to-br from-slate-950 via-slate-900 to-rose-950/25 px-4 py-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Radio className="h-4 w-4 text-rose-400" aria-hidden="true" />
                  <span className="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[11px] font-semibold text-rose-200">
                    실시간 경보 컨텍스트
                  </span>
                  <span
                    className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                      LIVE_SEVERITY_BADGE[liveAlertSev] ??
                      "border-amber-500/50 bg-amber-500/15 text-amber-300"
                    }`}
                  >
                    {LIVE_SEVERITY_LABEL[liveAlertSev] ?? liveAlertSev.toUpperCase()}
                  </span>
                  <h2 className="font-mono text-sm font-bold text-slate-50">
                    {liveAlertName}
                  </h2>
                  <button
                    type="button"
                    onClick={onClearLiveAlert}
                    className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] text-slate-300 transition-colors hover:border-slate-600 hover:text-white"
                  >
                    <ArrowLeft className="h-3 w-3" aria-hidden="true" />
                    <span>시나리오로 돌아가기</span>
                  </button>
                </div>

                <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-slate-300">
                  <span className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-cyan-300">
                    대상: {liveAlertTarget}
                  </span>
                  {selectedLiveAlert.service_id && (
                    <span className="font-mono text-slate-400">
                      서비스: <strong className="text-slate-200">{selectedLiveAlert.service_id}</strong>
                    </span>
                  )}
                  {selectedLiveAlert.container && (
                    <span className="rounded border border-slate-800 bg-slate-900/80 px-1.5 py-0.5 font-mono text-slate-300">
                      container: {selectedLiveAlert.container}
                    </span>
                  )}
                  {selectedLiveAlert.timestamp && (
                    <span className="font-mono text-slate-500">
                      발생: {selectedLiveAlert.timestamp.replace("T", " ").slice(0, 19)}
                    </span>
                  )}
                </div>

                {liveAlertSummary && (
                  <p className="mt-2 text-xs font-medium leading-relaxed text-slate-100">
                    {liveAlertSummary}
                  </p>
                )}
                {liveAlertDescription && liveAlertDescription !== liveAlertSummary && (
                  <p className="mt-1 whitespace-pre-wrap break-words rounded border border-slate-800 bg-slate-950/80 px-2.5 py-1.5 text-[11px] leading-relaxed text-slate-300">
                    {liveAlertDescription}
                  </p>
                )}
              </div>

              <button
                type="button"
                disabled={running}
                onClick={handleAutoTriage}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-cyan-500 px-3 py-2 text-xs font-semibold text-slate-950 shadow-sm shadow-cyan-500/20 transition-colors hover:bg-cyan-400 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {running ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>{running ? "AI 원인 분석 중..." : "원클릭 AI 원인 분석"}</span>
              </button>
            </div>
          </div>
        ) : (
          <div className="border-b border-slate-800 bg-slate-950/60 px-4 py-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Radio
                    className={`h-4 w-4 ${liveAlertCount > 0 ? "text-rose-400" : "text-emerald-400"}`}
                    aria-hidden="true"
                  />
                  <h2 className="text-sm font-semibold text-slate-100">
                    실시간 경보 AI 분석 어시스턴트
                  </h2>
                  <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                    실시간 클러스터
                  </span>
                </div>
                <p className="mt-1 text-xs text-slate-400">
                  {liveAlertCount > 0
                    ? `현재 ${liveAlertCount}건의 실시간 경보가 감지되었습니다. 좌측 목록에서 경보를 선택해 주세요.`
                    : "현재 발화 중인 실시간 운영 경보가 없습니다."}
                </p>
              </div>

              <button
                type="button"
                disabled
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-cyan-500 px-3 py-2 text-xs font-semibold text-slate-950 shadow-sm shadow-cyan-500/20 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
                <span>원클릭 AI 원인 분석</span>
              </button>
            </div>
          </div>
        )
      ) : (
        <div className="border-b border-slate-800 bg-slate-950/60 px-4 py-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <Bot className="h-4 w-4 text-cyan-400" aria-hidden="true" />
                <h2 className="text-sm font-semibold text-slate-100">
                  AI 장애 분석 어시스턴트
                </h2>
                {inc && (
                  <span className="rounded border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 font-mono text-xs font-bold text-cyan-200">
                    {inc.incident_id}
                  </span>
                )}
                <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  {mode === "drill" ? "모의 훈련" : "실시간 클러스터"}
                </span>
              </div>

              {loadingDetail && selectedIncidentId && !inc ? (
                <p className="mt-1.5 text-xs text-slate-400">장애 상세 정보 불러오는 중...</p>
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
                      SLO 목표: 오류율 &lt; {inc.slo_error_rate}% · P95 &lt; {inc.slo_p95_ms}ms
                    </span>
                  </div>
                </>
              ) : (
                <p className="mt-1 text-xs text-slate-400">
                  좌측 [장애 훈련 시나리오] 목록에서 분석할 인시던트를 선택해 주세요.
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
              <span>{running ? "AI 원인 분석 중..." : "원클릭 자동 원인 분석"}</span>
            </button>
          </div>

          {/* Telemetry Snapshot + Deterministic Anomaly Findings */}
          {activeDetail && latestMetric && (
            <div className="mt-2.5 grid grid-cols-3 gap-1.5 sm:grid-cols-6">
              <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
                <div className="text-[10px] text-slate-400">초당 요청(RPS)</div>
                <div className="font-mono text-xs font-semibold text-slate-100">
                  {latestMetric.rps}
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
                <div className="text-[10px] text-slate-400">오류율</div>
                <div
                  className={`font-mono text-xs font-semibold ${
                    latestMetric.error_rate_pct > 3 ? "text-rose-300" : "text-emerald-300"
                  }`}
                >
                  {latestMetric.error_rate_pct}%
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
                <div className="text-[10px] text-slate-400">P95 지연(ms)</div>
                <div
                  className={`font-mono text-xs font-semibold ${
                    latestMetric.p95_latency_ms > 2000 ? "text-rose-300" : "text-slate-100"
                  }`}
                >
                  {latestMetric.p95_latency_ms}
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
                <div className="text-[10px] text-slate-400">DB 풀 점유</div>
                <div
                  className={`font-mono text-xs font-semibold ${
                    latestMetric.db_pool_usage_pct > 80 ? "text-amber-300" : "text-slate-100"
                  }`}
                >
                  {latestMetric.db_pool_usage_pct}%
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
                <div className="text-[10px] text-slate-400">메모리</div>
                <div
                  className={`font-mono text-xs font-semibold ${
                    latestMetric.memory_usage_pct > 85 ? "text-rose-300" : "text-slate-100"
                  }`}
                >
                  {latestMetric.memory_usage_pct}%
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/90 px-2 py-1">
                <div className="text-[10px] text-slate-400">대기열</div>
                <div className="font-mono text-xs font-semibold text-slate-100">
                  {latestMetric.queue_depth}
                </div>
              </div>
            </div>
          )}

          {activeDetail && activeDetail.detection.findings.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {activeDetail.detection.findings.map((f) => (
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
          {activeDetail && (
            <details className="trace-item mt-2 rounded border border-slate-800/90 bg-slate-900/50">
              <summary className="flex cursor-pointer items-center gap-1.5 px-2.5 py-1.5 text-[11px] font-medium text-slate-300 hover:text-white">
                <ChevronDown
                  className="trace-chevron h-3.5 w-3.5 text-slate-400"
                  aria-hidden="true"
                />
                <Database className="h-3 w-3 text-cyan-400" aria-hidden="true" />
                <span>
                  시드 근거 원시 데이터 보기 (배포 {activeDetail.deployments.length}건 · 에러로그{" "}
                  {activeDetail.error_logs.length}건)
                </span>
              </summary>
              <div className="grid gap-2 border-t border-slate-800 p-2.5 text-[11px] md:grid-cols-2">
                <div>
                  <div className="mb-1 font-semibold text-slate-300">최근 배포</div>
                  {activeDetail.deployments.length === 0 ? (
                    <p className="text-slate-500">최근 변경 배포 없음</p>
                  ) : (
                    <ul className="space-y-1">
                      {activeDetail.deployments.slice(0, 3).map((d) => (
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
                  {activeDetail.error_logs.length === 0 ? (
                    <p className="text-slate-500">에러 로그 없음</p>
                  ) : (
                    <ul className="space-y-1">
                      {activeDetail.error_logs.slice(0, 3).map((l) => (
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
      )}

      {/* Conversation & Ticket Area */}
      <div className="console-scroll flex-1 space-y-4 overflow-y-auto p-4">
        {!hasActiveTarget ? (
          isLiveTab ? (
            <div className="rounded-xl border border-dashed border-slate-800 bg-slate-950/40 p-6 text-center">
              <Radio
                className={`mx-auto h-7 w-7 ${
                  liveAlertCount > 0 ? "text-rose-400" : "text-emerald-400"
                }`}
                aria-hidden="true"
              />
              <h3 className="mt-2 text-sm font-semibold text-slate-200">
                {liveAlertCount > 0
                  ? "실시간 경보를 선택해 진단을 시작하세요"
                  : "활성 실시간 경보 없음"}
              </h3>
              <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                {liveAlertCount > 0
                  ? "좌측 [실시간 경보] 목록에서 경보 카드를 선택하거나 [AI 원인 분석 →] 버튼을 눌러 실시간 진단을 시작해 주세요."
                  : "현재 운영 클러스터에 활성 이상 경보가 없습니다. [장애 훈련 시나리오] 탭에서 7대 시나리오를 체험할 수 있습니다."}
              </p>
            </div>
          ) : loadingDetail && selectedIncidentId ? (
            <div className="rounded-xl border border-dashed border-slate-800 bg-slate-950/40 p-6 text-center">
              <Loader2
                className="mx-auto h-7 w-7 animate-spin text-cyan-400"
                aria-hidden="true"
              />
              <p className="mt-2 text-xs text-slate-400">
                인시던트 상세 정보를 불러오는 중입니다...
              </p>
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-slate-800 bg-slate-950/40 p-6 text-center">
              <Bot className="mx-auto h-7 w-7 text-cyan-400/80" aria-hidden="true" />
              <h3 className="mt-2 text-sm font-semibold text-slate-200">
                분석할 시나리오를 선택해 주세요
              </h3>
              <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                좌측 [장애 훈련 시나리오] 목록에서 분석할 인시던트(INC-101~INC-107)를 선택해 주세요.
              </p>
            </div>
          )
        ) : (
          <>
            {/* Existing / Active HITL Action Tickets for Selected Target */}
            {tickets.length > 0 && (
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-amber-300">
                    <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                    운영자 승인 조치 티켓 ({tickets.length})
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
                  AI 장애 분석 어시스턴트 대기 중
                </h3>
                <p className="mt-1 text-xs text-slate-400">
                  상단의{" "}
                  <strong className="text-cyan-300">
                    {selectedLiveAlert ? "[원클릭 AI 원인 분석]" : "[원클릭 자동 원인 분석]"}
                  </strong>
                  을 누르거나 아래 질의 입력창에서 AI 도구 기반 원인 분석을 실행하세요.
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
                        AI 원인 분석 실행 중 — 메트릭 · 배포 · 로그 · 운영 런북 조회 중...
                      </span>
                    </div>
                  ) : turn.error ? (
                    <div className="rounded border border-rose-500/40 bg-rose-950/40 p-2.5 text-xs text-rose-200">
                      원인 분석 오류: {turn.error}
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
                            {turn.response.steps_used}단계
                          </span>
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-slate-300">
                            {STOPPED_REASON_LABEL[turn.response.stopped_reason] ??
                              turn.response.stopped_reason}
                          </span>
                          {turn.response.fallback_triggered && (
                            <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-amber-200">
                              클라우드 자동 우회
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
          </>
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
              !hasActiveTarget
                ? isLiveTab
                  ? liveAlertCount > 0
                    ? "좌측 [실시간 경보] 목록에서 경보를 선택해 주세요..."
                    : "현재 활성 경보가 없습니다. [장애 훈련 시나리오] 탭에서 인시던트를 선택하세요..."
                  : "좌측 [장애 훈련 시나리오] 목록에서 인시던트를 선택해 주세요..."
                : selectedLiveAlert
                  ? `${liveAlertName} (${liveAlertTarget})에 대해 질문하거나 원인 분석을 요청하세요... (Enter 전송)`
                  : inc
                    ? `${inc.incident_id} (${inc.service_id})에 대해 질문하거나 원인 분석을 요청하세요... (Enter 전송)`
                    : "인시던트를 선택하고 질의를 입력하세요..."
            }
            disabled={running || !hasActiveTarget}
            className="min-h-[44px] flex-1 resize-none rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none disabled:opacity-60"
          />
          <button
            type="submit"
            disabled={running || !hasActiveTarget || !input.trim()}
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
