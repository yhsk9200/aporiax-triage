import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  CloudOff,
  Filter,
  Flame,
  Lock,
  Radio,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type {
  AppMode,
  ClusterStatusResponse,
  IncidentSummary,
  LiveAlertItem,
  LiveAlertsResponse,
} from "../types/api";
import { TermTooltip } from "./TermTooltip";

type PanelTab = "live" | "scenarios";

interface IncidentListPanelProps {
  mode: AppMode;
  incidents: IncidentSummary[];
  clusterStatus: ClusterStatusResponse | null;
  liveAlerts: LiveAlertsResponse | null;
  selectedIncidentId: string;
  selectedLiveAlertId: string | null;
  onSelectIncident: (incidentId: string) => void;
  onSelectLiveAlert: (alert: LiveAlertItem) => void;
  onAnalyzeLiveAlert: (alert: LiveAlertItem) => void;
  loading: boolean;
}

const SEVERITY_BADGE: Record<string, string> = {
  critical: "border-rose-500/50 bg-rose-500/15 text-rose-300",
  high: "border-orange-500/50 bg-orange-500/15 text-orange-300",
  warning: "border-amber-500/50 bg-amber-500/15 text-amber-300",
  info: "border-sky-500/50 bg-sky-500/15 text-sky-300",
};

const STATUS_BADGE: Record<string, string> = {
  open: "border-rose-500/30 bg-rose-950/60 text-rose-200",
  monitoring: "border-cyan-500/30 bg-cyan-950/60 text-cyan-200",
  resolved: "border-emerald-500/30 bg-emerald-950/60 text-emerald-200",
};

const SEVERITY_LABEL: Record<string, string> = {
  critical: "치명",
  high: "높음",
  warning: "경고",
  medium: "보통",
  info: "정보",
  low: "낮음",
};

const STATUS_LABEL: Record<string, string> = {
  open: "진행 중",
  monitoring: "관찰 중",
  resolved: "해결됨",
};

function formatAlertTarget(alert: LiveAlertItem): string {
  const workload = alert.pod || alert.service_id;
  if (alert.namespace && workload) {
    return `${alert.namespace}/${workload}`;
  }
  return alert.namespace || workload || "cluster";
}

export function IncidentListPanel({
  mode,
  incidents,
  clusterStatus,
  liveAlerts,
  selectedIncidentId,
  selectedLiveAlertId,
  onSelectIncident,
  onSelectLiveAlert,
  onAnalyzeLiveAlert,
  loading,
}: IncidentListPanelProps) {
  const liveLogs = liveAlerts?.logs ?? [];
  const liveAlertCount = liveLogs.length;

  const [activeTab, setActiveTab] = useState<PanelTab>(() =>
    liveAlertCount > 0 ? "live" : "scenarios",
  );
  const [severityFilter, setSeverityFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");

  const prevModeRef = useRef<AppMode>(mode);
  const userSwitchedTabRef = useRef<boolean>(false);

  useEffect(() => {
    if (prevModeRef.current !== mode) {
      prevModeRef.current = mode;
      if (mode === "live") {
        setActiveTab("live");
      }
    }
  }, [mode]);

  useEffect(() => {
    if (!userSwitchedTabRef.current && liveAlertCount > 0) {
      setActiveTab("live");
    }
  }, [liveAlertCount]);

  const handleTabChange = (tab: PanelTab) => {
    userSwitchedTabRef.current = true;
    setActiveTab(tab);
  };

  const filteredIncidents = useMemo(() => {
    return incidents.filter((item) => {
      if (severityFilter !== "all" && item.severity !== severityFilter) return false;
      if (statusFilter !== "all" && item.status !== statusFilter) return false;
      return true;
    });
  }, [incidents, severityFilter, statusFilter]);

  const severities = ["all", "critical", "high", "warning", "info"];
  const statuses = ["all", "open", "monitoring"];

  const watchdogOk = Boolean(liveAlerts?.watchdog_ok);
  const suppressedMetaCount = liveAlerts?.suppressed_meta_count ?? 0;
  const isOutOfCluster = liveAlerts
    ? liveAlerts.status !== "OK"
    : clusterStatus?.overall_status !== "Connected";

  return (
    <aside
      aria-label="실시간 경보 및 장애 시나리오"
      className="flex h-full flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900/75"
    >
      {/* Panel Header */}
      <div className="border-b border-slate-800 px-3.5 py-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <Flame className="h-4 w-4 text-rose-400" aria-hidden="true" />
            <span>운영 관제 &amp; 장애 목록</span>
          </h2>
          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
            경보 {liveAlertCount} · 시나리오 {incidents.length}
          </span>
        </div>

        {/* Grounded Operational Safety & Status Header Card */}
        <div className="mt-2.5 rounded-lg border border-emerald-500/25 bg-gradient-to-br from-slate-950 via-slate-900 to-cyan-950/30 p-3">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold text-emerald-300">
            <Lock className="h-3.5 w-3.5 shrink-0 text-cyan-300" aria-hidden="true" />
            <span>관측 모드: Read-Only · 조치 시 운영자 승인 필수</span>
          </div>

          <div className="mt-1.5 text-xs font-medium text-slate-200">
            실시간 활성 경보{" "}
            <span
              className={`font-mono font-bold ${
                liveAlertCount > 0 ? "text-rose-300" : "text-cyan-300"
              }`}
            >
              {liveAlertCount}건
            </span>{" "}
            <span className="text-slate-500">/</span> 훈련 시나리오{" "}
            <span className="font-mono font-semibold text-slate-100">
              {incidents.length}종
            </span>
          </div>

          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {watchdogOk ? (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-200">
                <ShieldCheck className="h-3 w-3 text-emerald-300" aria-hidden="true" />
                <span>Alertmanager 정상 (Watchdog 수신 중)</span>
                {suppressedMetaCount > 0 && (
                  <TermTooltip
                    term="메타 경보 자동 필터링"
                    description={`Alertmanager 정상 동작 확인용 Watchdog·InfoInhibitor 등 메타 경보 ${suppressedMetaCount}건은 실제 장애 목록에서 자동으로 제외되었습니다.`}
                    align="left"
                  />
                )}
              </span>
            ) : liveAlerts?.status && liveAlerts.status !== "OK" ? (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/35 bg-amber-500/10 px-2.5 py-0.5 text-[11px] font-medium text-amber-200">
                <CloudOff className="h-3 w-3 text-amber-300" aria-hidden="true" />
                <span>클러스터 외부 실행 중</span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-700 bg-slate-800/80 px-2.5 py-0.5 text-[11px] text-slate-300">
                <Radio className="h-3 w-3 text-slate-400" aria-hidden="true" />
                <span>Alertmanager 상태 확인 중</span>
              </span>
            )}
          </div>
        </div>

        {/* Two Clear Tabs */}
        <div
          role="tablist"
          aria-label="경보 및 훈련 시나리오 탭"
          className="mt-2.5 grid grid-cols-2 gap-1 rounded-lg border border-slate-800 bg-slate-950/90 p-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "live"}
            onClick={() => handleTabChange("live")}
            className={`inline-flex items-center justify-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-medium transition-colors ${
              activeTab === "live"
                ? "bg-slate-800 text-slate-50 ring-1 ring-cyan-400/40"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Radio
              className={`h-3.5 w-3.5 ${
                liveAlertCount > 0 ? "text-rose-400" : "text-emerald-400"
              }`}
              aria-hidden="true"
            />
            <span>실시간 경보 (Live)</span>
            {liveAlertCount >= 1 && (
              <span className="rounded-full border border-rose-500/50 bg-rose-500/20 px-1.5 py-0.2 font-mono text-[10px] font-bold text-rose-200">
                {liveAlertCount}
              </span>
            )}
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "scenarios"}
            onClick={() => handleTabChange("scenarios")}
            className={`inline-flex items-center justify-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-medium transition-colors ${
              activeTab === "scenarios"
                ? "bg-slate-800 text-slate-50 ring-1 ring-cyan-400/40"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <span>장애 훈련 시나리오 ({incidents.length})</span>
          </button>
        </div>

        {/* Severity & Status Filters (Scenarios tab only) */}
        {activeTab === "scenarios" && (
          <div className="mt-2.5 space-y-1.5">
            <div className="flex flex-wrap items-center gap-1" role="group" aria-label="심각도 필터">
              <Filter className="mr-0.5 h-3 w-3 text-slate-500" aria-hidden="true" />
              {severities.map((sev) => (
                <button
                  key={sev}
                  type="button"
                  onClick={() => setSeverityFilter(sev)}
                  aria-pressed={severityFilter === sev}
                  className={`rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                    severityFilter === sev
                      ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-400/40"
                      : "bg-slate-800/70 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {sev === "all" ? "전체 심각도" : (SEVERITY_LABEL[sev] ?? sev.toUpperCase())}
                </button>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-1" role="group" aria-label="상태 필터">
              {statuses.map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setStatusFilter(st)}
                  aria-pressed={statusFilter === st}
                  className={`rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                    statusFilter === st
                      ? "bg-slate-700 text-slate-100 ring-1 ring-slate-500/60"
                      : "bg-slate-800/50 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {st === "all" ? "전체 상태" : (STATUS_LABEL[st] ?? st)}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Tab Content Area */}
      <div className="console-scroll flex-1 space-y-2 overflow-y-auto p-3" role="tabpanel">
        {activeTab === "live" ? (
          liveAlertCount > 0 ? (
            liveLogs.map((alert) => {
              const alertTitle = alert.alertname || alert.error_code;
              const sevKey = (alert.severity || alert.level || "warning").toLowerCase();
              const sevClass =
                SEVERITY_BADGE[sevKey] ??
                "border-amber-500/50 bg-amber-500/15 text-amber-300";
              const sevLabel = SEVERITY_LABEL[sevKey] ?? sevKey.toUpperCase();
              const target = formatAlertTarget(alert);
              const summaryText = alert.summary || alert.message;
              const isSelected = selectedLiveAlertId === alert.log_id;

              return (
                <div
                  key={alert.log_id}
                  className={`rounded-lg border p-3 transition-all ${
                    isSelected
                      ? "border-rose-400/70 bg-rose-950/25 shadow-sm shadow-rose-500/10 ring-1 ring-rose-400/30"
                      : "border-slate-800 bg-slate-950/60 hover:border-slate-700 hover:bg-slate-900"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => onSelectLiveAlert(alert)}
                    aria-current={isSelected ? "true" : undefined}
                    className="w-full text-left focus:outline-none"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <span
                          className={`shrink-0 rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${sevClass}`}
                        >
                          {sevLabel}
                        </span>
                        <span className="truncate font-mono text-xs font-bold text-slate-100">
                          {alertTitle}
                        </span>
                      </div>
                      <span className="shrink-0 font-mono text-[10px] text-slate-500">
                        {alert.log_id}
                      </span>
                    </div>

                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className="rounded border border-slate-700/80 bg-slate-900 px-1.5 py-0.5 font-mono text-cyan-300">
                        {target}
                      </span>
                      {alert.container && (
                        <span className="rounded border border-slate-800 bg-slate-900/70 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                          container: {alert.container}
                        </span>
                      )}
                      {alert.service_id && alert.pod && alert.service_id !== alert.pod && (
                        <span className="font-mono text-[10px] text-slate-400">
                          ({alert.service_id})
                        </span>
                      )}
                    </div>

                    <p className="mt-1.5 line-clamp-2 text-xs leading-snug text-slate-300">
                      {summaryText}
                    </p>
                  </button>

                  <div className="mt-2.5 flex items-center justify-between border-t border-slate-800/80 pt-2">
                    <span className="font-mono text-[10px] text-slate-500">
                      {alert.timestamp ? alert.timestamp.replace("T", " ").slice(0, 19) : "live"}
                    </span>
                    <button
                      type="button"
                      onClick={() => onAnalyzeLiveAlert(alert)}
                      className="inline-flex items-center gap-1 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1 text-[11px] font-semibold text-cyan-200 transition-colors hover:border-cyan-400/70 hover:bg-cyan-500/25"
                    >
                      <Sparkles className="h-3 w-3" aria-hidden="true" />
                      <span>AI 원인 분석</span>
                      <ArrowRight className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </div>
                </div>
              );
            })
          ) : !isOutOfCluster || liveAlerts?.status === "OK" || watchdogOk ? (
            <div className="rounded-lg border border-emerald-500/25 bg-emerald-950/15 p-5 text-center">
              <CheckCircle2
                className="mx-auto h-7 w-7 text-emerald-400"
                aria-hidden="true"
              />
              <p className="mt-2 text-xs font-semibold text-emerald-200">
                현재 운영 클러스터 이상 경보 없음 (정상)
              </p>
              <p className="mt-1 text-[11px] text-slate-400">
                Watchdog 하트비트가 정상 수신 중이며 발화 중인 장애 경보가 없습니다.
                {suppressedMetaCount > 0 &&
                  ` (메타 경보 ${suppressedMetaCount}건 자동 제외)`}
              </p>
            </div>
          ) : (
            <div className="rounded-lg border border-amber-500/25 bg-amber-950/15 p-4 text-center">
              <CloudOff className="mx-auto h-6 w-6 text-amber-300" aria-hidden="true" />
              <p className="mt-2 text-xs font-semibold text-amber-200">
                클러스터 외부 실행 중
              </p>
              <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
                실시간 Alertmanager 경보는 K8s 클러스터 내부 연동 시 표시됩니다. 로컬 환경에서는{" "}
                <strong className="text-slate-200">장애 훈련 시나리오</strong> 탭의
                INC-101~107로 AI 원인 분석을 테스트할 수 있습니다.
              </p>
              <button
                type="button"
                onClick={() => handleTabChange("scenarios")}
                className="mt-3 inline-flex items-center gap-1 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-3 py-1 text-[11px] font-semibold text-cyan-200 hover:bg-cyan-500/25"
              >
                <span>장애 훈련 시나리오 보기</span>
                <ArrowRight className="h-3 w-3" aria-hidden="true" />
              </button>
            </div>
          )
        ) : loading && incidents.length === 0 ? (
          <div className="space-y-2">
            {[1, 2, 3].map((idx) => (
              <div
                key={idx}
                className="h-24 animate-pulse rounded-lg border border-slate-800 bg-slate-800/40"
              />
            ))}
          </div>
        ) : filteredIncidents.length === 0 ? (
          <div className="rounded-lg border border-slate-800 bg-slate-950/50 p-4 text-center text-xs text-slate-400">
            필터 조건에 맞는 인시던트가 없습니다.
          </div>
        ) : (
          filteredIncidents.map((inc) => {
            const isSelected = !selectedLiveAlertId && inc.incident_id === selectedIncidentId;
            const sevClass =
              SEVERITY_BADGE[inc.severity] ??
              "border-slate-600 bg-slate-800 text-slate-300";
            const statusClass =
              STATUS_BADGE[inc.status] ??
              "border-slate-600 bg-slate-800 text-slate-300";
            const anomalyCount = inc.detection.findings.length;

            return (
              <button
                key={inc.incident_id}
                type="button"
                onClick={() => onSelectIncident(inc.incident_id)}
                aria-current={isSelected ? "true" : undefined}
                className={`w-full rounded-lg border p-3 text-left transition-all ${
                  isSelected
                    ? "border-cyan-400/70 bg-cyan-950/25 shadow-sm shadow-cyan-500/10 ring-1 ring-cyan-400/30"
                    : "border-slate-800 bg-slate-950/60 hover:border-slate-700 hover:bg-slate-900"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono text-xs font-bold text-cyan-300">
                      {inc.incident_id}
                    </span>
                    <span
                      className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${sevClass}`}
                    >
                      {SEVERITY_LABEL[inc.severity] ?? inc.severity}
                    </span>
                    <span
                      className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${statusClass}`}
                    >
                      {STATUS_LABEL[inc.status] ?? inc.status}
                    </span>
                  </div>
                  {(inc.pending_tickets_count ?? 0) > 0 && (
                    <span className="rounded-full border border-amber-400/50 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
                      승인대기 {inc.pending_tickets_count}
                    </span>
                  )}
                </div>

                <div className="mt-1.5 text-xs font-medium leading-snug text-slate-100">
                  {inc.title}
                </div>

                <div className="mt-2 flex flex-wrap items-center justify-between gap-1.5 text-[11px] text-slate-400">
                  <span className="font-mono text-slate-300">{inc.service_id}</span>
                  <div className="flex items-center gap-2">
                    {inc.detection.is_anomaly ? (
                      <span className="inline-flex items-center gap-1 text-rose-300">
                        <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                        임계치 {anomalyCount}건 초과
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 text-emerald-300">
                        <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                        정상 범위 (오탐 점검)
                      </span>
                    )}
                    <span className="text-slate-500">기준 {inc.mttr_baseline_min}분</span>
                  </div>
                </div>

                {inc.related_services && inc.related_services.length > 0 && (
                  <div className="mt-1.5 flex items-center gap-1 text-[10px] text-amber-300/90">
                    <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                    <span>연계: {inc.related_services.join(", ")}</span>
                  </div>
                )}
              </button>
            );
          })
        )}
      </div>
    </aside>
  );
}
