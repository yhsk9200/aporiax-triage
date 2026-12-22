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
      ? `Ollama (${status.primary_model})`
      : status?.active_provider === "gemini"
        ? `Cloud Gemini (${status.fallback_model ?? "gemini-2.5-flash"})`
        : status?.active_provider ?? "Ollama gemma4";

  return (
    <aside
      aria-label="Model Gateway & In-Memory Queue 모니터"
      className="flex h-full flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900/75"
    >
      {/* Header */}
      <div className="border-b border-slate-800 px-3.5 py-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <Network className="h-4 w-4 text-cyan-400" aria-hidden="true" />
            <span>Model Gateway &amp; Queue</span>
          </h2>
          <button
            type="button"
            onClick={onProbe}
            disabled={probing}
            className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-slate-200 hover:border-slate-600 disabled:opacity-50"
          >
            {probing ? "Probe 중..." : "TCP 1.5s Probe"}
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
              <div className="text-[11px] text-slate-400">활성 LLM Provider</div>
              <div className="mt-0.5 flex items-center gap-1.5 text-xs font-semibold text-slate-100">
                <Cpu className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
                <span className="font-mono">{activeProviderLabel}</span>
              </div>
            </div>
            <span
              className={`rounded-full border px-2.5 py-0.5 font-mono text-[10px] font-semibold ${CIRCUIT_BADGE[circuitState]}`}
            >
              CB: {circuitState}
            </span>
          </div>

          <div className="mt-2.5 grid grid-cols-2 gap-2 border-t border-slate-800/80 pt-2 text-[11px]">
            <div>
              <span className="text-slate-400">1순위 (Mac/Local):</span>
              <div className="font-mono text-slate-200">
                {status?.primary_provider ?? "ollama"} · {status?.primary_model ?? "gemma4:12b"}
              </div>
            </div>
            <div>
              <span className="text-slate-400">폴백 (Cloud):</span>
              <div className="font-mono text-slate-200">
                {status?.fallback_provider ?? "gemini"} ·{" "}
                {status?.fallback_model ?? "gemini-2.5-flash"}
              </div>
            </div>
          </div>

          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-400">
            <span>TCP 타임아웃: {status?.tcp_healthcheck_timeout_sec ?? 1.5}s</span>
            <span>
              헬스체크:{" "}
              <strong
                className={
                  status?.last_healthcheck_ok === false
                    ? "text-rose-300"
                    : "text-emerald-300"
                }
              >
                {status?.last_healthcheck_ok === null
                  ? "미실행"
                  : status?.last_healthcheck_ok
                    ? "REACHABLE"
                    : "UNREACHABLE"}
              </strong>
            </span>
            <span>연속 실패: {status?.consecutive_failures ?? 0}</span>
          </div>
        </div>

        {/* Semaphore Slots & In-Memory Queue Depth */}
        <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3">
          <div className="flex items-center justify-between text-xs">
            <span className="inline-flex items-center gap-1.5 font-medium text-slate-200">
              <Gauge className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
              asyncio.Semaphore 슬롯
            </span>
            <span className="font-mono text-[11px] text-cyan-300">
              {activeSlots} / {maxConcurrent} (Peak {status?.peak_active_slots ?? 0})
            </span>
          </div>

          <div className="mt-2 flex gap-1.5" aria-label="Semaphore 슬롯 점유 현황">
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
            <span className="font-medium text-slate-200">인메모리 큐 깊이</span>
            <span className="font-mono text-[11px] text-amber-300">
              {queueDepth} / {maxQueueSize} (Peak {status?.peak_queue_depth ?? 0})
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
            <span>대기 타임아웃: {status?.queue_timeout_ms ?? 3000} ms</span>
            <span>초과 정책: {status?.queue_full_policy ?? "reject"}</span>
          </div>
        </div>

        {/* Aggregate Gateway KPIs */}
        <div className="grid grid-cols-3 gap-1.5">
          <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-2">
            <div className="text-[10px] text-slate-400">평균 큐 대기</div>
            <div className="mt-0.5 font-mono text-xs font-semibold text-slate-100">
              {(status?.avg_queue_wait_ms ?? 0).toFixed(1)} ms
            </div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-2">
            <div className="text-[10px] text-slate-400">평균 TTFT</div>
            <div className="mt-0.5 font-mono text-xs font-semibold text-cyan-300">
              {(status?.avg_ttft_ms ?? 0).toFixed(1)} ms
            </div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-2">
            <div className="text-[10px] text-slate-400">평균 처리속도</div>
            <div className="mt-0.5 font-mono text-xs font-semibold text-emerald-300">
              {(status?.avg_tokens_per_sec ?? 0).toFixed(1)} tok/s
            </div>
          </div>
        </div>

        <div className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-1.5 font-mono text-[11px] text-slate-300">
          <span>요청 {status?.total_requests ?? 0}</span>
          <span className="text-emerald-300">성공 {status?.total_success ?? 0}</span>
          <span className="text-amber-300">폴백 {status?.total_fallbacks ?? 0}</span>
          <span className="text-rose-300">429 {status?.total_rejected_429 ?? 0}</span>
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
              <span>Mac Host 오프라인 폴백 시뮬레이션</span>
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
                <option value="reject">429 Reject</option>
                <option value="fallback">Gemini Fallback</option>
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
                  Peak Q: {loadTestResult.summary.peak_queue_depth} · Peak Slot:{" "}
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
                    title={`Primary OK: ${loadTestResult.summary.succeeded_primary}`}
                  />
                )}
                {loadTestResult.summary.fallback_triggered > 0 && (
                  <div
                    className="bg-amber-400"
                    style={{
                      width: `${(loadTestResult.summary.fallback_triggered / loadTestResult.summary.total) * 100}%`,
                    }}
                    title={`Gemini Fallback: ${loadTestResult.summary.fallback_triggered}`}
                  />
                )}
                {loadTestResult.summary.rejected_429 > 0 && (
                  <div
                    className="bg-rose-400"
                    style={{
                      width: `${(loadTestResult.summary.rejected_429 / loadTestResult.summary.total) * 100}%`,
                    }}
                    title={`429 QueueFull: ${loadTestResult.summary.rejected_429}`}
                  />
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px]">
                <span className="text-emerald-300">
                  Primary OK: {loadTestResult.summary.succeeded_primary}
                </span>
                <span className="text-amber-300">
                  Fallback: {loadTestResult.summary.fallback_triggered}
                </span>
                <span className="text-rose-300">
                  429 Rejected: {loadTestResult.summary.rejected_429}
                </span>
                <span className="text-slate-400">
                  Avg Wait: {loadTestResult.summary.avg_queue_wait_ms}ms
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
                      title={`#${item.index} ${item.provider} (${item.status}) | wait ${item.queue_wait_ms}ms | ttft ${item.ttft_ms}ms`}
                      className={`rounded border px-1.5 py-1 text-center font-mono text-[10px] ${chipColor}`}
                    >
                      <div className="font-bold">#{item.index}</div>
                      <div className="truncate text-[9px] opacity-90">
                        {item.http_status === 429
                          ? "429"
                          : item.fallback_triggered
                            ? "FB"
                            : "OK"}{" "}
                        {Math.round(item.queue_wait_ms)}m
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
                폴백 이력 있음
              </span>
            )}
          </div>

          {logs.length === 0 ? (
            <p className="py-4 text-center text-xs text-slate-500">
              아직 기록된 게이트웨이 호출이 없습니다. 트리아지나 부하 테스트를 실행하세요.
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
                      Provider
                    </th>
                    <th scope="col" className="border-b border-slate-800 px-2 py-1.5 text-right">
                      Wait
                    </th>
                    <th scope="col" className="border-b border-slate-800 px-2 py-1.5 text-right">
                      TTFT
                    </th>
                    <th scope="col" className="border-b border-slate-800 px-2 py-1.5 text-right">
                      tok/s
                    </th>
                    <th scope="col" className="border-b border-slate-800 px-2 py-1.5 text-center">
                      FB
                    </th>
                    <th scope="col" className="border-b border-slate-800 px-2 py-1.5 text-right">
                      Status
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 font-mono">
                  {logs.map((row) => (
                    <tr key={row.request_id} className="hover:bg-slate-900/60">
                      <td data-label="Provider" className="px-2 py-1.5 text-slate-200">
                        <div className="font-semibold text-cyan-300">{row.provider}</div>
                        <div className="max-w-[110px] truncate text-[10px] text-slate-500">
                          {row.model}
                        </div>
                      </td>
                      <td
                        data-label="Wait(ms)"
                        className="px-2 py-1.5 text-right text-slate-300"
                      >
                        {row.queue_wait_ms.toFixed(0)}ms
                      </td>
                      <td
                        data-label="TTFT(ms)"
                        className="px-2 py-1.5 text-right text-slate-300"
                      >
                        {row.ttft_ms.toFixed(0)}ms
                      </td>
                      <td
                        data-label="tok/s"
                        className="px-2 py-1.5 text-right text-emerald-300"
                      >
                        {row.tokens_per_sec.toFixed(1)}
                      </td>
                      <td data-label="Fallback" className="px-2 py-1.5 text-center">
                        {row.fallback_triggered ? (
                          <span className="rounded bg-amber-500/20 px-1 py-0.5 text-[10px] text-amber-300">
                            YES
                          </span>
                        ) : (
                          <span className="text-slate-500">-</span>
                        )}
                      </td>
                      <td data-label="Status" className="px-2 py-1.5 text-right">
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
