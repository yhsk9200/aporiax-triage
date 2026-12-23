import { useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Filter,
  Flame,
  Radio,
  ShieldAlert,
} from "lucide-react";
import type {
  AppMode,
  ClusterStatusResponse,
  IncidentSummary,
  LiveAlertsResponse,
  MttrSummary,
} from "../types/api";
import { TermTooltip } from "./TermTooltip";

interface IncidentListPanelProps {
  mode: AppMode;
  incidents: IncidentSummary[];
  mttrSummary: MttrSummary;
  clusterStatus: ClusterStatusResponse | null;
  liveAlerts: LiveAlertsResponse | null;
  selectedIncidentId: string;
  onSelectIncident: (incidentId: string) => void;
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
  warning: "주의",
  medium: "보통",
  info: "정보",
  low: "낮음",
};

const STATUS_LABEL: Record<string, string> = {
  open: "진행 중",
  monitoring: "관찰 중",
  resolved: "해결됨",
};

const CLUSTER_STATUS_LABEL: Record<string, string> = {
  "Unavailable (Out-of-Cluster)": "클러스터 외부 실행 중",
  Connected: "클러스터 연결됨",
  Degraded: "일부 연결 지연",
};

export function IncidentListPanel({
  mode,
  incidents,
  mttrSummary,
  clusterStatus,
  liveAlerts,
  selectedIncidentId,
  onSelectIncident,
  loading,
}: IncidentListPanelProps) {
  const [severityFilter, setSeverityFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");

  const filteredIncidents = useMemo(() => {
    return incidents.filter((item) => {
      if (severityFilter !== "all" && item.severity !== severityFilter) return false;
      if (statusFilter !== "all" && item.status !== statusFilter) return false;
      return true;
    });
  }, [incidents, severityFilter, statusFilter]);

  const severities = ["all", "critical", "high", "warning", "info"];
  const statuses = ["all", "open", "monitoring"];

  return (
    <aside
      aria-label="장애 목록 및 복구 목표"
      className="flex h-full flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900/75"
    >
      {/* Panel Header */}
      <div className="border-b border-slate-800 px-3.5 py-3">
        <div className="flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <Flame className="h-4 w-4 text-rose-400" aria-hidden="true" />
            <span>장애 목록 &amp; 복구 목표</span>
            <TermTooltip
              term="MTTR"
              description="평균 장애 복구 시간(Mean Time To Recovery). AI 원인 역추적으로 기존 수동 45분을 3분으로 단축하는 것이 목표입니다."
              align="left"
            />
          </h2>
          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
            {filteredIncidents.length}/{incidents.length}건
          </span>
        </div>

        {/* MTTR Target KPI Card */}
        <div className="mt-2.5 rounded-lg border border-cyan-500/25 bg-gradient-to-br from-slate-950 via-slate-900 to-cyan-950/30 p-3">
          <div className="flex items-center justify-between text-[11px] font-medium text-cyan-300">
            <span className="inline-flex items-center gap-1">
              <Clock className="h-3.5 w-3.5" aria-hidden="true" />
              평균 복구 시간(MTTR) 단축 목표
            </span>
            <span className="rounded-full bg-cyan-500/15 px-2 py-0.5 font-mono text-cyan-200">
              -{mttrSummary.estimated_reduction_pct}%
            </span>
          </div>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="text-sm font-medium text-slate-400 line-through">
              평균 {Math.round(mttrSummary.avg_baseline_min)}분
            </span>
            <span className="text-slate-500" aria-hidden="true">
              →
            </span>
            <span className="text-lg font-bold tracking-tight text-emerald-300">
              {mttrSummary.target_min}분 목표
            </span>
          </div>
          <p className="mt-1 text-[11px] text-slate-400">
            임계치 기반 이상 감지 · AI 자동 원인 분석 · 근거 자동 인용
          </p>
        </div>

        {/* Severity & Status Filters */}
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
      </div>

      {/* Live Cluster Alerts Banner when in Live Mode */}
      {mode === "live" && (
        <div className="border-b border-slate-800 bg-slate-950/70 px-3.5 py-2.5">
          <div className="flex items-center justify-between text-xs font-medium">
            <span className="inline-flex items-center gap-1.5 text-emerald-300">
              <Radio className="h-3.5 w-3.5" aria-hidden="true" />
              실시간 경보 피드(Alertmanager)
            </span>
            <span className="font-mono text-[11px] text-slate-400">
              {CLUSTER_STATUS_LABEL[clusterStatus?.badge ?? "Unavailable (Out-of-Cluster)"] ??
                clusterStatus?.badge ??
                "클러스터 외부 실행 중"}
            </span>
          </div>
          {liveAlerts && liveAlerts.status !== "OK" ? (
            <p className="mt-1 text-[11px] text-amber-300/90">
              클러스터 외부 실행 중 ({liveAlerts.status}): 실시간 알림 대신 시드 카탈로그를 유지합니다.
            </p>
          ) : liveAlerts && liveAlerts.logs.length > 0 ? (
            <ul className="mt-1.5 space-y-1">
              {liveAlerts.logs.slice(0, 3).map((al) => (
                <li
                  key={al.log_id}
                  className="rounded border border-rose-500/30 bg-rose-950/30 px-2 py-1 text-[11px] text-rose-200"
                >
                  <span className="font-mono font-semibold">{al.error_code}</span> · {al.service_id}
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-1 text-[11px] text-slate-400">활성 Alertmanager 알림 0건</p>
          )}
        </div>
      )}

      {/* Incident List */}
      <div className="console-scroll flex-1 space-y-2 overflow-y-auto p-3">
        {loading && incidents.length === 0 ? (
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
            const isSelected = inc.incident_id === selectedIncidentId;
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
