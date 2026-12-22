import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "./apiClient";
import type {
  GatewayLogItem,
  GatewayLogsResponse,
  GatewayStatus,
  LoadTestRequest,
  LoadTestResponse,
} from "../types/api";

export function useGatewayMonitor() {
  const [status, setStatus] = useState<GatewayStatus | null>(null);
  const [logs, setLogs] = useState<GatewayLogItem[]>([]);
  const [loadTestResult, setLoadTestResult] = useState<LoadTestResponse | null>(null);
  const [loadingStatus, setLoadingStatus] = useState<boolean>(true);
  const [probing, setProbing] = useState<boolean>(false);
  const [runningLoadTest, setRunningLoadTest] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const refreshGateway = useCallback(async (probe = false) => {
    if (probe) setProbing(true);
    try {
      const [gwStatus, gwLogs] = await Promise.all([
        apiFetch<GatewayStatus>(`/api/gateway/status${probe ? "?probe=true" : ""}`),
        apiFetch<GatewayLogsResponse>("/api/gateway/logs?limit=25"),
      ]);
      setStatus(gwStatus);
      setLogs(gwLogs.logs);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to fetch gateway status");
    } finally {
      setLoadingStatus(false);
      if (probe) setProbing(false);
    }
  }, []);

  useEffect(() => {
    void refreshGateway(false);
    const timer = window.setInterval(() => {
      void refreshGateway(false);
    }, 5000);
    return () => window.clearInterval(timer);
  }, [refreshGateway]);

  const runLoadTest = useCallback(
    async (options?: LoadTestRequest) => {
      setRunningLoadTest(true);
      setError(null);
      try {
        const res = await apiFetch<LoadTestResponse>("/api/gateway/load-test", {
          method: "POST",
          body: JSON.stringify({
            concurrency: 15,
            mode: "simulate",
            queue_full_policy: options?.queue_full_policy ?? "reject",
            simulate_unreachable: options?.simulate_unreachable ?? false,
            ...options,
          }),
        });
        setLoadTestResult(res);
        setStatus(res.gateway_status);
        const gwLogs = await apiFetch<GatewayLogsResponse>("/api/gateway/logs?limit=25");
        setLogs(gwLogs.logs);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Load test failed");
      } finally {
        setRunningLoadTest(false);
      }
    },
    [],
  );

  return {
    status,
    logs,
    loadTestResult,
    loadingStatus,
    probing,
    runningLoadTest,
    error,
    refreshGateway,
    runLoadTest,
  };
}
