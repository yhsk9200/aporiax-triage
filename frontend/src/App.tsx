import { useCallback, useState } from "react";
import { GatewayMonitorPanel } from "./components/GatewayMonitorPanel";
import { IncidentListPanel } from "./components/IncidentListPanel";
import { TopHeader } from "./components/TopHeader";
import { TriageCopilotPanel } from "./components/TriageCopilotPanel";
import { useGatewayMonitor } from "./hooks/useGatewayMonitor";
import { useIncidents } from "./hooks/useIncidents";
import { useTriageCopilot } from "./hooks/useTriageCopilot";
import type { AppMode, LiveAlertItem } from "./types/api";

export function App() {
  const [mode, setMode] = useState<AppMode>("drill");
  const [selectedLiveAlert, setSelectedLiveAlert] = useState<LiveAlertItem | null>(null);

  const {
    incidents,
    clusterStatus,
    liveAlerts,
    selectedIncidentId,
    setSelectedIncidentId,
    selectedDetail,
    loadingList,
    loadingDetail,
    error: incidentsError,
    refreshClusterStatus,
    refreshLiveAlerts,
    refreshIncidents,
    refreshDetail,
  } = useIncidents(mode);

  const {
    status: gatewayStatus,
    logs: gatewayLogs,
    loadTestResult,
    probing,
    runningLoadTest,
    error: gatewayError,
    refreshGateway,
    runLoadTest,
  } = useGatewayMonitor();

  const handleAfterMutation = useCallback(() => {
    void refreshIncidents();
    void refreshLiveAlerts();
    if (selectedIncidentId) {
      void refreshDetail(selectedIncidentId);
    }
    void refreshGateway(false);
  }, [refreshIncidents, refreshLiveAlerts, refreshDetail, refreshGateway, selectedIncidentId]);

  const {
    turns,
    tickets,
    running: runningTriage,
    decidingTicketId,
    ticketError,
    sendTriagePrompt,
    sendLiveAlertTriage,
    decideTicket,
    reloadTickets,
  } = useTriageCopilot(selectedIncidentId, mode, selectedLiveAlert, handleAfterMutation);

  const handleSelectIncident = useCallback(
    (incidentId: string) => {
      setSelectedLiveAlert(null);
      setSelectedIncidentId(incidentId);
    },
    [setSelectedIncidentId],
  );

  const handleSelectLiveAlert = useCallback((alert: LiveAlertItem) => {
    setSelectedLiveAlert(alert);
  }, []);

  const handleAnalyzeLiveAlert = useCallback(
    (alert: LiveAlertItem) => {
      setSelectedLiveAlert(alert);
      setMode("live");
      const alertName = alert.alertname || alert.error_code;
      const target = `${alert.namespace ?? ""}/${alert.pod ?? alert.service_id}`;
      const prompt = `[실시간 경보] ${alertName} (${target}) 원인을 조회하고 안전한 대응 가이드를 제시해줘.`;
      void sendLiveAlertTriage(alert, prompt);
    },
    [sendLiveAlertTriage],
  );

  const handleRefreshAll = () => {
    void refreshClusterStatus();
    void refreshLiveAlerts();
    void refreshIncidents();
    if (selectedIncidentId) {
      void refreshDetail(selectedIncidentId);
    }
    void reloadTickets();
    void refreshGateway(false);
  };

  return (
    <div className="flex min-h-dvh flex-col bg-slate-950 text-slate-100">
      <TopHeader
        mode={mode}
        onModeChange={setMode}
        clusterStatus={clusterStatus}
        onRefreshAll={handleRefreshAll}
        refreshing={loadingList || loadingDetail}
      />

      {incidentsError && (
        <div
          role="alert"
          className="mx-auto mt-2 w-full max-w-[1920px] px-4"
        >
          <div className="rounded-lg border border-rose-500/40 bg-rose-950/60 px-3 py-2 text-xs text-rose-200">
            API 연결 오류: {incidentsError}
          </div>
        </div>
      )}

      <main className="mx-auto grid w-full max-w-[1920px] flex-1 grid-cols-1 gap-3 p-3 lg:h-[calc(100dvh-69px)] lg:grid-cols-[320px_minmax(0,1fr)_390px] xl:grid-cols-[340px_minmax(0,1fr)_420px]">
        <IncidentListPanel
          mode={mode}
          incidents={incidents}
          clusterStatus={clusterStatus}
          liveAlerts={liveAlerts}
          selectedIncidentId={selectedIncidentId}
          selectedLiveAlertId={selectedLiveAlert?.log_id ?? null}
          onSelectIncident={handleSelectIncident}
          onSelectLiveAlert={handleSelectLiveAlert}
          onAnalyzeLiveAlert={handleAnalyzeLiveAlert}
          loading={loadingList}
        />

        <TriageCopilotPanel
          mode={mode}
          detail={selectedDetail}
          selectedLiveAlert={selectedLiveAlert}
          loadingDetail={loadingDetail}
          turns={turns}
          tickets={tickets}
          running={runningTriage}
          decidingTicketId={decidingTicketId}
          ticketError={ticketError}
          onRunTriage={sendTriagePrompt}
          onAnalyzeLiveAlert={handleAnalyzeLiveAlert}
          onClearLiveAlert={() => setSelectedLiveAlert(null)}
          onDecideTicket={decideTicket}
        />

        <GatewayMonitorPanel
          status={gatewayStatus}
          logs={gatewayLogs}
          loadTestResult={loadTestResult}
          probing={probing}
          runningLoadTest={runningLoadTest}
          error={gatewayError}
          onProbe={() => void refreshGateway(true)}
          onRunLoadTest={runLoadTest}
        />
      </main>
    </div>
  );
}

export default App;
