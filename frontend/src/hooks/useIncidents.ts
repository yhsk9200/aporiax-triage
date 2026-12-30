import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "./apiClient";
import type {
  AppMode,
  ClusterStatusResponse,
  IncidentDetailResponse,
  IncidentListResponse,
  IncidentSummary,
  LiveAlertsResponse,
  MttrSummary,
} from "../types/api";

export function useIncidents(mode: AppMode) {
  const [incidents, setIncidents] = useState<IncidentSummary[]>([]);
  const [mttrSummary, setMttrSummary] = useState<MttrSummary>({
    avg_baseline_min: 45,
    target_min: 3,
    estimated_reduction_pct: 93.3,
  });
  const [clusterStatus, setClusterStatus] = useState<ClusterStatusResponse | null>(null);
  const [liveAlerts, setLiveAlerts] = useState<LiveAlertsResponse | null>(null);
  const [selectedIncidentId, setSelectedIncidentId] = useState<string>("INC-101");
  const [selectedDetail, setSelectedDetail] = useState<IncidentDetailResponse | null>(null);
  const [loadingList, setLoadingList] = useState<boolean>(true);
  const [loadingDetail, setLoadingDetail] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const refreshClusterStatus = useCallback(async () => {
    try {
      const status = await apiFetch<ClusterStatusResponse>("/api/cluster/status");
      setClusterStatus(status);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load cluster status");
    }
  }, []);

  const refreshLiveAlerts = useCallback(async () => {
    try {
      const alerts = await apiFetch<LiveAlertsResponse>("/api/live/alerts");
      setLiveAlerts(alerts);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load live alerts");
    }
  }, []);

  const refreshIncidents = useCallback(async () => {
    setLoadingList(true);
    setError(null);
    try {
      const data = await apiFetch<IncidentListResponse>(`/api/incidents?mode=${mode}`);
      setIncidents(data.incidents);
      setMttrSummary(data.mttr_summary);
      if (data.cluster_status) {
        setClusterStatus(data.cluster_status);
      }
      if (data.live_alerts) {
        setLiveAlerts(data.live_alerts);
      }
      if (
        data.incidents.length > 0 &&
        !data.incidents.some((item) => item.incident_id === selectedIncidentId)
      ) {
        setSelectedIncidentId(data.incidents[0].incident_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load incidents");
    } finally {
      setLoadingList(false);
    }
  }, [mode, selectedIncidentId]);

  const refreshDetail = useCallback(
    async (incidentId: string) => {
      if (!incidentId) return;
      setLoadingDetail(true);
      try {
        const detail = await apiFetch<IncidentDetailResponse>(
          `/api/incidents/${encodeURIComponent(incidentId)}?mode=${mode}`,
        );
        setSelectedDetail(detail);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load incident detail");
      } finally {
        setLoadingDetail(false);
      }
    },
    [mode],
  );

  useEffect(() => {
    void refreshClusterStatus();
    void refreshLiveAlerts();
  }, [refreshClusterStatus, refreshLiveAlerts]);

  useEffect(() => {
    void refreshIncidents();
  }, [refreshIncidents]);

  useEffect(() => {
    if (selectedIncidentId) {
      void refreshDetail(selectedIncidentId);
    }
  }, [selectedIncidentId, refreshDetail]);

  return {
    incidents,
    mttrSummary,
    clusterStatus,
    liveAlerts,
    selectedIncidentId,
    setSelectedIncidentId,
    selectedDetail,
    loadingList,
    loadingDetail,
    error,
    refreshClusterStatus,
    refreshLiveAlerts,
    refreshIncidents,
    refreshDetail,
  };
}
