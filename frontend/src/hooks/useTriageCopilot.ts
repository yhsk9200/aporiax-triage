import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "./apiClient";
import type {
  ActionTicket,
  AppMode,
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

export function useTriageCopilot(
  incidentId: string,
  mode: AppMode,
  onAfterMutation?: () => void,
) {
  const [turnsByIncident, setTurnsByIncident] = useState<Record<string, CopilotTurn[]>>({});
  const [tickets, setTickets] = useState<ActionTicket[]>([]);
  const [running, setRunning] = useState<boolean>(false);
  const [decidingTicketId, setDecidingTicketId] = useState<string | null>(null);
  const [ticketError, setTicketError] = useState<string | null>(null);

  const loadTickets = useCallback(async () => {
    if (!incidentId) return;
    try {
      const data = await apiFetch<TicketsListResponse>(
        `/api/tickets?incident_id=${encodeURIComponent(incidentId)}`,
      );
      setTickets(data.tickets);
      setTicketError(null);
    } catch (err) {
      setTicketError(err instanceof Error ? err.message : "Failed to load tickets");
    }
  }, [incidentId]);

  useEffect(() => {
    void loadTickets();
  }, [loadTickets]);

  const sendTriagePrompt = useCallback(
    async (message: string) => {
      const trimmed = message.trim();
      if (!trimmed || running) return;

      const turnId = `turn-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      const initialTurn: CopilotTurn = {
        id: turnId,
        incidentId,
        mode,
        prompt: trimmed,
        createdAt: new Date().toISOString(),
        pending: true,
      };

      setTurnsByIncident((prev) => ({
        ...prev,
        [incidentId]: [...(prev[incidentId] ?? []), initialTurn],
      }));
      setRunning(true);

      try {
        const res = await apiFetch<TriageResponse>("/api/agent/triage", {
          method: "POST",
          body: JSON.stringify({
            incident_id: incidentId,
            message: trimmed,
            mode,
          }),
        });
        setTurnsByIncident((prev) => ({
          ...prev,
          [incidentId]: (prev[incidentId] ?? []).map((t) =>
            t.id === turnId ? { ...t, pending: false, response: res } : t,
          ),
        }));
        await loadTickets();
        onAfterMutation?.();
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Triage request failed";
        setTurnsByIncident((prev) => ({
          ...prev,
          [incidentId]: (prev[incidentId] ?? []).map((t) =>
            t.id === turnId ? { ...t, pending: false, error: msg } : t,
          ),
        }));
      } finally {
        setRunning(false);
      }
    },
    [incidentId, mode, running, loadTickets, onAfterMutation],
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
        setTurnsByIncident((prev) => {
          const current = prev[incidentId] ?? [];
          return {
            ...prev,
            [incidentId]: current.map((turn) =>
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
    [incidentId, onAfterMutation],
  );

  return {
    turns: turnsByIncident[incidentId] ?? [],
    tickets,
    running,
    decidingTicketId,
    ticketError,
    sendTriagePrompt,
    decideTicket,
    reloadTickets: loadTickets,
  };
}
