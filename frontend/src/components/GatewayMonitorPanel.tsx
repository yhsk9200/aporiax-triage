import { useId, useState } from "react";
import {
  Activity,
  Cpu,
  Gauge,
  Loader2,
  Network,
  Play,
  ShieldAlert,
  Zap,
} from "lucide-react";
import type {
  GatewayLogItem,
  GatewayStatus,
  LoadTestResponse,
} from "../types/api";
import { TermTooltip } from "./TermTooltip";

interface GatewayMonitorPanelProps {
  status: GatewayStatus | null;
  logs: GatewayLogItem[];
  loadTestResult: LoadTestResponse | null;
  probing: boolean;
  runningLoadTest: boolean;
  error: string | null;
  onProbe: () => void;
  onRunLoadTest: (options: {
    concurrency: number;
    simulate_unreachable: boolean;
    queue_full_policy: "reject" | "fallback";
  }) => Promise<void>;
}

const CIRCUIT_BADGE: Record<GatewayStatus["circuit_state"], string> = {
  CLOSED: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  HALF_OPEN: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  OPEN: "border-rose-500/40 bg-rose-500/15 text-rose-300",
};

const CIRCUIT_LABEL: Record<GatewayStatus["circuit_state"], string> = {
  CLOSED: "차단기: 정상",
  OPEN: "차단기: 우회 중",
  HALF_OPEN: "차단기: 복구 확인",
};

const QUEUE_POLICY_LABEL: Record<"reject" | "fallback", string> = {
  reject: "429 거절",
  fallback: "클라우드 우회",
};

export function GatewayMonitorPanel({
  status,
  logs,
  loadTestResult,
  probing,
  runningLoadTest,
  error,
  onProbe,
  onRunLoadTest,
}: GatewayMonitorPanelProps) {
  const [simulateUnreachable, setSimulateUnreachable] = useState(false);
  const [queueFullPolicy, setQueueFullPolicy] = useState<"reject" | "fallback">("reject");
  const logsHeadingId = useId();
  const unreachableId = useId();
  const policyId = useId();

  const activeSlots = status?.active_slots ?? 0;
  const maxConcurrent = status?.max_concurrent ?? 3;
  const queueDepth = status?.queue_depth ?? 0;
  const maxQueueSize = status?.max_queue_size ?? 12;
  const queuePct = maxQueueSize > 0 ? Math.min(100, Math.round((queueDepth / maxQueueSize) * 100)) : 0;

  const circuitState = status?.circuit_state ?? "CLOSED";
  const activeProviderLabel =
    status?.active_provider === "ollama"
      ? `로컬 Ollama (${status.primary_model})`
      : status?.active_provider === "gemini"
        ? `클라우드 Gemini (${status.fallback_model ?? "gemini-2.5-flash"})`
        : status?.active_provider ?? "로컬 Ollama gemma4";

  return (
    <aside
      aria-label="AI 모델 게이트웨이 및 요청 큐 모니터"
      className="flex h-full flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900/75"
    >
      {/* Header */}
      <div className="border-b border-slate-800 px-3.5 py-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <Network className="h-4 w-4 text-cyan-400" aria-hidden="true" />
            <span>AI 모델 게이트웨이 &amp; 요청 큐</span>
          </h2>
          <button
            type="button"
            onClick={onProbe}
            disabled={probing}
            title="로컬 AI 모델 서버로의 1.5초 TCP 연결 상태를 점검합니다"
            className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-slate-200 hover:border-slate-600 disabled:opacity-50"
          >
            {probing ? "연결 확인 중..." : "연결 확인 (1.5초)"}
          </button>
        </div>
        {error && (
          <div className="mt-2 rounded border border-rose-500/40 bg-rose-950/40 px-2.5 py-1 text-[11px] text-rose-200">
            {error}
          </div>
        )}
      </div>

      {/* Scrollable Body */}
      <div className="console-scroll flex-1 space-y-3 overflow-y-auto p-3.5">
        {/* Provider & Circuit Breaker Card */}
        <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3">
          <div className="flex items-center justify-between gap-2">
            <div>
              <div className="text-[11px] text-slate-400">활성 AI 모델</div>
              <div className="mt-0.5 flex items-center gap-1.5 text-xs font-semibold text-slate-100">
                <Cpu className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
                <span className="font-mono">{activeProviderLabel}</span>
              </div>
            </div>
            <div className="flex items-center gap-1">
              <span
                className={`rounded-full border px-2.5 py-0.5 font-mono text-[10px] font-semibold ${CIRCUIT_BADGE[circuitState]}`}
              >
                {CIRCUIT_LABEL[circuitState]}
              </span>
              <TermTooltip
                term="서킷브레이커"
                description="로컬 Mac GPU가 슬립·오프라인일 때 1.5초 만에 감지해 15초간 Cloud Gemini로 자동 우회하는 안전 차단기입니다."
                align="right"
              />
            </div>
          </div>

          <div className="mt-2.5 grid grid-cols-2 gap-2 border-t border-slate-800/80 pt-2 text-[11px]">
            <div>
              <span className="text-slate-400">1순위 (로컬 Mac):</span>
              <div className="font-mono text-slate-200">
                {status?.primary_provider ?? "ollama"} · {status?.primary_model ?? "gemma4:12b"}
              </div>
            </div>
            <div>
              <span className="text-slate-400">예비 우회 (클라우드):</span>
              <div className="font-mono text-slate-200">
                {status?.fallback_provider ?? "gemini"} ·{" "}
                {status?.fallback_model ?? "gemini-2.5-flash"}
              </div>
            </div>
          </div>

          <div className="mt-2 space-y-1 border-t border-slate-800/60 pt-2 text-[10px] text-slate-400">
            <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
              <span>
                1순위(로컬 Mac):{" "}
                <strong
                  className={
                    status?.last_healthcheck_ok == null
                      ? "text-slate-300"
                      : status.last_healthcheck_ok
                        ? "text-emerald-300"
                        : status.fallback_configured
                          ? "text-amber-300"
                          : "text-rose-300"
                  }
                >
                  {status?.last_healthcheck_ok == null
                    ? "미실행"
                    : status.last_healthcheck_ok
                      ? "연결됨"
                      : "미연결 (슬립)"}
                </strong>
              </span>
              <span>
                예비(Gemini):{" "}
                <strong
                  className={
                    !status?.fallback_configured
                      ? "text-rose-300"
                      : status.active_provider === "gemini" ||
                          circuitState === "OPEN"
                        ? "text-emerald-300 font-semibold"
                        : "text-emerald-300"
                  }
                >
                  {!status?.fallback_configured
                    ? "미설정"
                    : status.active_provider === "gemini" ||
                        circuitState === "OPEN"
                      ? "정상 우회 서빙 중"
                      : "정상 대기"}
                </strong>
              </span>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 text-slate-400">
              <span>TCP 타임아웃: {status?.tcp_healthcheck_timeout_sec ?? 1.5}초</span>
              <span>연속 실패: {status?.consecutive_failures ?? 0}</span>
            </div>
          </div>
        </div>

        {/* Semaphore Slots & In-Memory Queue Depth */}
        <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3">
          <div className="flex items-center justify-between text-xs">
            <span className="inline-flex items-center gap-1.5 font-medium text-slate-200">
              <Gauge className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
              동시 처리 슬롯
              <TermTooltip
                term="동시 처리 슬롯"
                description="Python asyncio.Semaphore로 동시 AI 추론 개수를 제한해 로컬 GPU 메모리 초과(OOM)를 방지합니다."
                align="left"
              />
            </span>
            <span className="font-mono text-[11px] text-cyan-300">
              {activeSlots} / {maxConcurrent} (최대 {status?.peak_active_slots ?? 0})
            </span>
          </div>

          <div className="mt-2 flex gap-1.5" aria-label="동시 처리 슬롯 점유 현황">
            {Array.from({ length: maxConcurrent }).map((_, idx) => {
              const occupied = idx < activeSlots;
              return (
                <div
                  key={idx}
                  className={`h-2.5 flex-1 rounded-sm transition-colors ${
                    occupied ? "bg-cyan-400" : "bg-slate-800"
                  }`}
                />
              );
            })}
          </div>

          <div className="mt-3 flex items-center justify-between text-xs">
            <span className="inline-flex items-center gap-1.5 font-medium text-slate-200">
              인메모리 대기열
              <TermTooltip
                term="인메모리 대기열"
                description="처리 슬롯이 가득 차면 요청을 서버 메모리에 잠시 줄 세우고, 제한 시간(3초) 초과 시 클라우드 모델로 자동 우회합니다."
                align="left"
              />
            </span>
            <span className="font-mono text-[11px] text-amber-300">
              {queueDepth} / {maxQueueSize} (최대 {status?.peak_queue_depth ?? 0})
            </span>
          </div>
          <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-slate-800">
            <div
              className={`h-full transition-all ${
                queuePct >= 80 ? "bg-rose-400" : "bg-amber-400"
              }`}
              style={{ width: `${queuePct}%` }}
            />
          </div>
          <div className="mt-1.5 flex items-center justify-between text-[10px] text-slate-400">
            <span>대기 제한 시간: {status?.queue_timeout_ms ?? 3000} ms</span>
            <span>
              초과 정책:{" "}
              {QUEUE_POLICY_LABEL[status?.queue_full_policy ?? "reject"] ??
                status?.queue_full_policy ??
                "429 거절"}
            </span>
          </div>
        </div>

        {/* Aggregate Gateway KPIs */}
        <div className="grid grid-cols-3 gap-1.5">
          <div className="flex flex-col justify-between rounded-lg border border-slate-800 bg-slate-950/75 p-2">
            <div className="flex h-4 items-center text-[10px] leading-none text-slate-400">
              평균 큐 대기
            </div>
            <div className="mt-1 font-mono text-xs font-semibold text-slate-100">
              {(status?.avg_queue_wait_ms ?? 0).toFixed(1)} ms
            </div>
          </div>
          <div className="flex flex-col justify-between rounded-lg border border-slate-800 bg-slate-950/75 p-2">
            <div className="flex h-4 items-center gap-1 text-[10px] leading-none text-slate-400">
              <span>첫 응답(TTFT)</span>
              <TermTooltip
                term="TTFT"
                description="첫 토큰 응답 시간(Time To First Token). 질문 후 AI 답변의 첫 글자가 나오기까지 걸리는 시간입니다."
                align="center"
              />
            </div>
            <div className="mt-1 font-mono text-xs font-semibold text-cyan-300">
              {(status?.avg_ttft_ms ?? 0).toFixed(1)} ms
            </div>
          </div>
          <div className="flex flex-col justify-between rounded-lg border border-slate-800 bg-slate-950/75 p-2">
            <div className="flex h-4 items-center text-[10px] leading-none text-slate-400">
              평균 처리속도
            </div>
            <div className="mt-1 font-mono text-xs font-semibold text-emerald-300">
              {(status?.avg_tokens_per_sec ?? 0).toFixed(1)} 토큰/초
            </div>
          </div>
        </div>

        <div className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-1.5 font-mono text-[11px] text-slate-300">
          <span>요청 {status?.total_requests ?? 0}</span>
          <span className="text-emerald-300">성공 {status?.total_success ?? 0}</span>
          <span className="text-amber-300">우회 {status?.total_fallbacks ?? 0}</span>
          <span className="text-rose-300">429 거절 {status?.total_rejected_429 ?? 0}</span>
        </div>

        {/* 15-Concurrency Load Test Trigger & Live Visualization */}
        <div className="rounded-lg border border-cyan-500/30 bg-slate-950/85 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-100">
              <Zap className="h-3.5 w-3.5 text-amber-400" aria-hidden="true" />
              동시 15건 부하 테스트
            </span>
            <button
              type="button"
              disabled={runningLoadTest}
              onClick={() =>
                void onRunLoadTest({
                  concurrency: 15,
                  simulate_unreachable: simulateUnreachable,
                  queue_full_policy: queueFullPolicy,
                })
              }
              className="inline-flex items-center gap-1.5 rounded-md bg-amber-500 px-2.5 py-1.5 text-xs font-semibold text-slate-950 transition-colors hover:bg-amber-400 disabled:opacity-50"
            >
              {runningLoadTest ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>{runningLoadTest ? "투입 중..." : "동시 15건 부하 테스트"}</span>
            </button>
          </div>

          <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-300">
            <label htmlFor={unreachableId} className="inline-flex cursor-pointer items-center gap-1.5">
              <input
                id={unreachableId}
                type="checkbox"
                checked={simulateUnreachable}
                onChange={(e) => setSimulateUnreachable(e.target.checked)}
                className="rounded border-slate-600 bg-slate-900"
              />
              <span>로컬 Mac 오프라인 우회 시뮬레이션</span>
            </label>
            <div className="inline-flex items-center gap-1">
              <label htmlFor={policyId} className="text-slate-400">
                초과 시:
              </label>
              <select
                id={policyId}
                value={queueFullPolicy}
                onChange={(e) =>
                  setQueueFullPolicy(e.target.value as "reject" | "fallback")
                }
                className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[11px] text-slate-200"
              >
                <option value="reject">429 거절</option>
                <option value="fallback">클라우드 우회</option>
              </select>
            </div>
          </div>

          {loadTestResult && (
            <div className="mt-3 space-y-2 border-t border-slate-800 pt-2.5">
              <div className="flex items-center justify-between text-[11px]">
                <span className="font-semibold text-cyan-300">
                  최근 부하 테스트 결과 ({loadTestResult.concurrency}건 ·{" "}
                  {loadTestResult.elapsed_ms.toFixed(0)} ms)
                </span>
                <span className="font-mono text-slate-400">
                  최대 대기: {loadTestResult.summary.peak_queue_depth} · 최대 슬롯:{" "}
                  {loadTestResult.summary.peak_active_slots}
                </span>
              </div>

              {/* Stacked Outcome Bar */}
              <div className="flex h-3 overflow-hidden rounded-full bg-slate-800">
                {loadTestResult.summary.succeeded_primary > 0 && (
                  <div
                    className="bg-emerald-400"
                    style={{
                      width: `${(loadTestResult.summary.succeeded_primary / loadTestResult.summary.total) * 100}%`,
                    }}
                    title={`로컬 모델 성공: ${loadTestResult.summary.succeeded_primary}`}
                  />
                )}
                {loadTestResult.summary.fallback_triggered > 0 && (
                  <div
                    className="bg-amber-400"
                    style={{
                      width: `${(loadTestResult.summary.fallback_triggered / loadTestResult.summary.total) * 100}%`,
                    }}
                    title={`클라우드 우회: ${loadTestResult.summary.fallback_triggered}`}
                  />
                )}
                {loadTestResult.summary.rejected_429 > 0 && (
                  <div
                    className="bg-rose-400"
                    style={{
                      width: `${(loadTestResult.summary.rejected_429 / loadTestResult.summary.total) * 100}%`,
                    }}
                    title={`429 대기열 초과: ${loadTestResult.summary.rejected_429}`}
                  />
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px]">
                <span className="text-emerald-300">
                  로컬 성공: {loadTestResult.summary.succeeded_primary}
                </span>
                <span className="text-amber-300">
                  자동 우회: {loadTestResult.summary.fallback_triggered}
                </span>
                <span className="text-rose-300">
                  429 거절: {loadTestResult.summary.rejected_429}
                </span>
                <span className="text-slate-400">
                  평균 대기: {loadTestResult.summary.avg_queue_wait_ms}ms
                </span>
              </div>

              {/* Per-request 15-item Mini Waterfall Grid */}
              <div className="grid grid-cols-5 gap-1">
                {loadTestResult.results.map((item) => {
                  const chipColor =
                    item.http_status === 429
                      ? "border-rose-500/40 bg-rose-950/50 text-rose-200"
                      : item.fallback_triggered
                        ? "border-amber-500/40 bg-amber-950/50 text-amber-200"
                        : "border-emerald-500/40 bg-emerald-950/50 text-emerald-200";
                  return (
                    <div
                      key={item.request_id}
                      title={`#${item.index} ${item.provider} (${item.status}) | 대기 ${item.queue_wait_ms}ms | 첫 응답 ${item.ttft_ms}ms`}
                      className={`rounded border px-1.5 py-1 text-center font-mono text-[10px] ${chipColor}`}
                    >
                      <div className="font-bold">#{item.index}</div>
                      <div className="truncate text-[9px] opacity-90">
                        {item.http_status === 429
                          ? "429"
                          : item.fallback_triggered
                            ? "우회"
                            : "정상"}{" "}
                        {Math.round(item.queue_wait_ms)}ms
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        {/* Recent Gateway Request Logs Table */}
        <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3">
          <div className="mb-2 flex items-center justify-between">
            <h3
              id={logsHeadingId}
              className="flex items-center gap-1.5 text-xs font-semibold text-slate-200"
            >
              <Activity className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
              최근 게이트웨이 요청 로그 ({logs.length})
            </h3>
            {logs.some((l) => l.fallback_triggered) && (
              <span className="inline-flex items-center gap-1 text-[10px] text-amber-300">
                <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                자동 우회 이력 있음
              </span>
            )}
          </div>

          {logs.length === 0 ? (
            <p className="py-4 text-center text-xs text-slate-500">
              아직 기록된 게이트웨이 호출이 없습니다. 원인 분석이나 부하 테스트를 실행하세요.
            </p>
          ) : (
            <div
              tabIndex={0}
              role="region"
              aria-labelledby={logsHeadingId}
              className="table-wrapper console-scroll rounded border border-slate-800/80"
            >
              <table className="gateway-table text-left text-[11px]">
                <thead className="bg-slate-900 text-[10px] uppercase text-slate-400">
                  <tr>
                    <th scope="col" className="border-b border-slate-800 px-2 py-1.5">
                      모델
                    </th>
                    <th scope="col" className="border-b border-slate-800 px-2 py-1.5 text-right">
                      대기
                    </th>
                    <th scope="col" className="border-b border-slate-800 px-2 py-1.5 text-right">
                      첫 응답
                    </th>
                    <th scope="col" className="border-b border-slate-800 px-2 py-1.5 text-right">
                      토큰/초
                    </th>
                    <th scope="col" className="border-b border-slate-800 px-2 py-1.5 text-center">
                      우회
                    </th>
                    <th scope="col" className="border-b border-slate-800 px-2 py-1.5 text-right">
                      상태
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 font-mono">
                  {logs.map((row) => (
                    <tr key={row.request_id} className="hover:bg-slate-900/60">
                      <td data-label="모델" className="px-2 py-1.5 text-slate-200">
                        <div className="font-semibold text-cyan-300">{row.provider}</div>
                        <div className="max-w-[110px] truncate text-[10px] text-slate-500">
                          {row.model}
                        </div>
                      </td>
                      <td
                        data-label="대기(ms)"
                        className="px-2 py-1.5 text-right text-slate-300"
                      >
                        {row.queue_wait_ms.toFixed(0)}ms
                      </td>
                      <td
                        data-label="첫 응답(ms)"
                        className="px-2 py-1.5 text-right text-slate-300"
                      >
                        {row.ttft_ms.toFixed(0)}ms
                      </td>
                      <td
                        data-label="토큰/초"
                        className="px-2 py-1.5 text-right text-emerald-300"
                      >
                        {row.tokens_per_sec.toFixed(1)}
                      </td>
                      <td data-label="자동 우회" className="px-2 py-1.5 text-center">
                        {row.fallback_triggered ? (
                          <span className="rounded bg-amber-500/20 px-1 py-0.5 text-[10px] text-amber-300">
                            우회
                          </span>
                        ) : (
                          <span className="text-slate-500">-</span>
                        )}
                      </td>
                      <td data-label="상태" className="px-2 py-1.5 text-right">
                        <span
                          className={`rounded px-1 py-0.5 text-[10px] ${
                            row.status.includes("FULL") || row.status.includes("ERR")
                              ? "bg-rose-500/20 text-rose-300"
                              : "bg-slate-800 text-slate-200"
                          }`}
                        >
                          {row.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
