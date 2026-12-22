import { Activity, Cloud, Cpu, RefreshCw, Server } from "lucide-react";
import type { AppMode, ClusterStatusResponse } from "../types/api";

interface TopHeaderProps {
  mode: AppMode;
  onModeChange: (mode: AppMode) => void;
  clusterStatus: ClusterStatusResponse | null;
  onRefreshAll: () => void;
  refreshing: boolean;
}

export function TopHeader({
  mode,
  onModeChange,
  clusterStatus,
  onRefreshAll,
  refreshing,
}: TopHeaderProps) {
  const overall = clusterStatus?.overall_status ?? "Unavailable (Out-of-Cluster)";
  const badgeText = clusterStatus?.badge ?? "Unavailable (Out-of-Cluster)";
  const isConnected = overall === "Connected";
  const isDegraded = overall === "Degraded";

  const badgeStyles = isConnected
    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
    : isDegraded
      ? "border-amber-500/40 bg-amber-500/15 text-amber-300"
      : "border-amber-500/40 bg-amber-950/60 text-amber-200";

  const dotStyles = isConnected
    ? "bg-emerald-400"
    : isDegraded
      ? "bg-amber-400"
      : "bg-amber-400";

  const components = clusterStatus?.components ?? {};

  return (
    <header className="border-b border-slate-800/90 bg-slate-900/95 px-4 py-3 backdrop-blur-sm">
      <div className="mx-auto flex max-w-[1920px] flex-wrap items-center justify-between gap-3">
        {/* Brand */}
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-cyan-500/30 bg-cyan-500/10 text-cyan-300">
            <Activity className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-base font-bold tracking-tight text-slate-50">
                aporiax-triage
              </h1>
              <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-cyan-300">
                AI Ops Console
              </span>
            </div>
            <p className="text-xs text-slate-400">
              Web/MSA &amp; LLM Serving Root-Cause Triage Agent
            </p>
          </div>
        </div>

        {/* Mode Toggle */}
        <div
          role="group"
          aria-label="데이터 소스 모드 전환"
          className="inline-flex rounded-lg border border-slate-700/80 bg-slate-950/90 p-1"
        >
          <button
            type="button"
            onClick={() => onModeChange("drill")}
            aria-pressed={mode === "drill"}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
              mode === "drill"
                ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-400/40"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Drill Mode (INC-101~107)</span>
          </button>
          <button
            type="button"
            onClick={() => onModeChange("live")}
            aria-pressed={mode === "live"}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
              mode === "live"
                ? "bg-emerald-500/20 text-emerald-200 ring-1 ring-emerald-400/40"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Cloud className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Live Cluster Mode (Prometheus/ArgoCD)</span>
          </button>
        </div>

        {/* Cluster Status Badge & Refresh */}
        <div className="flex flex-wrap items-center gap-2.5">
          <div
            className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium ${badgeStyles}`}
            title="Kubernetes Cluster Integration Status (Prometheus / Alertmanager / ArgoCD)"
          >
            <span className={`h-2 w-2 rounded-full ${dotStyles}`} aria-hidden="true" />
            <Server className="h-3.5 w-3.5 opacity-80" aria-hidden="true" />
            <span className="font-semibold">{badgeText}</span>
            {Object.keys(components).length > 0 && (
              <span className="hidden border-l border-current/25 pl-2 font-mono text-[11px] opacity-85 xl:inline">
                {Object.entries(components)
                  .map(([k, v]) => `${k}:${v.available ? "UP" : "OUT"}`)
                  .join(" · ")}
              </span>
            )}
          </div>

          <button
            type="button"
            onClick={onRefreshAll}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/80 px-2.5 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-slate-600 hover:bg-slate-800 disabled:opacity-50"
            title="상태 새로고침"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
            <span>새로고침</span>
          </button>
        </div>
      </div>
    </header>
  );
}
