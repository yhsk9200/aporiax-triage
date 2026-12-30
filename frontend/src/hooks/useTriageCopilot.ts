import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "./apiClient";
import type {
  ActionTicket,
  AppMode,
  LiveAlertContext,
  LiveAlertItem,
  TicketsListResponse,
  TriageResponse,
} from "../types/api";

export interface CopilotTurn {
  id: string;
  incidentId: string;
  mode: AppMode;
  prompt: string;
  createdAt: string;
  response?: TriageResponse;
  error?: string;
  pending: boolean;
}

export interface SendTriageOptions {
  liveAlert?: LiveAlertItem | null;
  modeOverride?: AppMode;
}

function toLiveAlertContext(alert: LiveAlertItem): LiveAlertContext {
  return {
    alertname: alert.alertname || alert.error_code,
    service_id: alert.service_id || null,
    severity: alert.severity || alert.level?.toLowerCase() || null,
    namespace: alert.namespace ?? null,
    pod: alert.pod ?? null,
    container: alert.container ?? null,
    summary: alert.summary || alert.message || null,
    description: alert.description || alert.trace_sample || null,
    timestamp: alert.timestamp || null,
  };
}

export function useTriageCopilot(
  incidentId: string,
  mode: AppMode,
  selectedLiveAlert: LiveAlertItem | null = null,
  onAfterMutation?: () => void,
) {
  const [turnsByTarget, setTurnsByTarget] = useState<Record<string, CopilotTurn[]>>({});
  const [tickets, setTickets] = useState<ActionTicket[]>([]);
  const [running, setRunning] = useState<boolean>(false);
  const [decidingTicketId, setDecidingTicketId] = useState<string | null>(null);
  const [ticketError, setTicketError] = useState<string | null>(null);

  const targetKey = selectedLiveAlert
    ? `live:${selectedLiveAlert.log_id}`
    : incidentId || "";

  const loadTickets = useCallback(async () => {
    if (!targetKey) {
      setTickets([]);
      setTicketError(null);
      return;
    }

    if (selectedLiveAlert) {
      const liveTickets: ActionTicket[] = [];
      const seen = new Set<string>();
      for (const turn of turnsByTarget[targetKey] ?? []) {
        const ticket = turn.response?.action_ticket;
        if (ticket && !seen.has(ticket.ticket_id)) {
          seen.add(ticket.ticket_id);
          liveTickets.push(ticket);
        }
      }
      setTickets(liveTickets);
      setTicketError(null);
      return;
    }

    if (!incidentId) {
      setTickets([]);
      setTicketError(null);
      return;
    }
    try {
      const data = await apiFetch<TicketsListResponse>(
        `/api/tickets?incident_id=${encodeURIComponent(incidentId)}`,
      );
      setTickets(data.tickets);
      setTicketError(null);
    } catch (err) {
      setTicketError(err instanceof Error ? err.message : "Failed to load tickets");
    }
  }, [incidentId, selectedLiveAlert, targetKey, turnsByTarget]);

  useEffect(() => {
    void loadTickets();
  }, [loadTickets]);

  const sendTriagePrompt = useCallback(
    async (message: string, options?: SendTriageOptions) => {
      const trimmed = message.trim();
      const activeLiveAlert =
        options && "liveAlert" in options ? (options.liveAlert ?? null) : selectedLiveAlert;
      if (!trimmed || running || (!activeLiveAlert && !incidentId)) return;

      const activeMode = options?.modeOverride ?? (activeLiveAlert ? "live" : mode);
      const key = activeLiveAlert ? `live:${activeLiveAlert.log_id}` : incidentId;

      const turnId = `turn-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      const initialTurn: CopilotTurn = {
        id: turnId,
        incidentId: key,
        mode: activeMode,
        prompt: trimmed,
        createdAt: new Date().toISOString(),
        pending: true,
      };

      setTurnsByTarget((prev) => ({
        ...prev,
        [key]: [...(prev[key] ?? []), initialTurn],
      }));
      setRunning(true);

      try {
        const payload = activeLiveAlert
          ? {
              incident_id: null,
              live_alert: toLiveAlertContext(activeLiveAlert),
              message: trimmed,
              mode: activeMode,
            }
          : {
              incident_id: incidentId,
              message: trimmed,
              mode: activeMode,
            };

        const res = await apiFetch<TriageResponse>("/api/agent/triage", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        setTurnsByTarget((prev) => ({
          ...prev,
          [key]: (prev[key] ?? []).map((t) =>
            t.id === turnId ? { ...t, pending: false, response: res } : t,
          ),
        }));
        if (!activeLiveAlert) {
          await loadTickets();
        }
        onAfterMutation?.();
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Triage request failed";
        setTurnsByTarget((prev) => ({
          ...prev,
          [key]: (prev[key] ?? []).map((t) =>
            t.id === turnId ? { ...t, pending: false, error: msg } : t,
          ),
        }));
      } finally {
        setRunning(false);
      }
    },
    [incidentId, mode, selectedLiveAlert, running, loadTickets, onAfterMutation],
  );

  const sendLiveAlertTriage = useCallback(
    async (alert: LiveAlertItem, message?: string) => {
      const alertName = alert.alertname || alert.error_code;
      const target = `${alert.namespace ?? ""}/${alert.pod ?? alert.service_id}`;
      const defaultPrompt = `[실시간 경보] ${alertName} (${target}) 원인을 조회하고 안전한 대응 가이드를 제시해줘.`;
      await sendTriagePrompt(message ?? defaultPrompt, {
        liveAlert: alert,
        modeOverride: "live",
      });
    },
    [sendTriagePrompt],
  );

  const decideTicket = useCallback(
    async (ticketId: string, decision: "approve" | "reject", reviewerNote: string) => {
      setDecidingTicketId(ticketId);
      setTicketError(null);
      try {
        const updated = await apiFetch<ActionTicket>(
          `/api/tickets/${encodeURIComponent(ticketId)}/${decision}`,
          {
            method: "POST",
            body: JSON.stringify({ reviewer_note: reviewerNote }),
          },
        );
        setTickets((prev) =>
          prev.map((item) => (item.ticket_id === ticketId ? updated : item)),
        );
        setTurnsByTarget((prev) => {
          const current = prev[targetKey] ?? [];
          return {
            ...prev,
            [targetKey]: current.map((turn) =>
              turn.response?.action_ticket?.ticket_id === ticketId
                ? {
                    ...turn,
                    response: {
                      ...turn.response,
                      action_ticket: updated,
                    },
                  }
                : turn,
            ),
          };
        });
        onAfterMutation?.();
      } catch (err) {
        setTicketError(err instanceof Error ? err.message : "Ticket decision failed");
      } finally {
        setDecidingTicketId(null);
      }
    },
    [targetKey, onAfterMutation],
  );

  return {
    turns: targetKey ? (turnsByTarget[targetKey] ?? []) : [],
    tickets: targetKey ? tickets : [],
    running,
    decidingTicketId,
    ticketError,
    sendTriagePrompt,
    sendLiveAlertTriage,
    decideTicket,
    reloadTickets: loadTickets,
  };
}
