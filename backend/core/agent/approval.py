"""Human-in-the-loop ticket approval state machine (SPEC.md Section 4.2)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.core.gateway.base import utc_now_iso

TicketStatus = Literal["PENDING_APPROVAL", "APPROVED", "REJECTED"]

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "PENDING_APPROVAL": frozenset({"APPROVED", "REJECTED"}),
    "APPROVED": frozenset(),
    "REJECTED": frozenset(),
}

_ENSURE_TICKETS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS action_tickets (
    ticket_id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL,
    action_type TEXT NOT NULL,
    proposed_payload_json TEXT NOT NULL,
    rationale TEXT NOT NULL,
    cited_ids_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PENDING_APPROVAL', 'APPROVED', 'REJECTED')),
    reviewer_note TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
)
"""


class TicketNotFoundError(LookupError):
    """Raised when an action ticket ID does not exist."""


class InvalidTransitionError(ValueError):
    """Raised when a ticket status transition violates the state machine."""


class ActionTicket(BaseModel):
    """Action proposal ticket created in PENDING_APPROVAL state."""

    ticket_id: str
    incident_id: str
    action_type: str
    proposed_payload: dict[str, Any] = Field(default_factory=dict)
    rationale: str
    cited_ids: list[str] = Field(default_factory=list)
    status: TicketStatus
    reviewer_note: str | None = None
    created_at: str
    decided_at: str | None = None


def _row_to_ticket(row: sqlite3.Row) -> ActionTicket:
    payload = json.loads(row["proposed_payload_json"]) if row["proposed_payload_json"] else {}
    cited = json.loads(row["cited_ids_json"]) if row["cited_ids_json"] else []
    return ActionTicket(
        ticket_id=row["ticket_id"],
        incident_id=row["incident_id"],
        action_type=row["action_type"],
        proposed_payload=payload if isinstance(payload, dict) else {"value": payload},
        rationale=row["rationale"],
        cited_ids=[str(x) for x in cited] if isinstance(cited, list) else [],
        status=row["status"],
        reviewer_note=row["reviewer_note"],
        created_at=row["created_at"],
        decided_at=row["decided_at"],
    )


class ApprovalStateMachine:
    """Enforces PENDING_APPROVAL -> APPROVED | REJECTED transitions atomically in SQLite."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(_ENSURE_TICKETS_TABLE_SQL)
        return conn

    def create_ticket(
        self,
        *,
        incident_id: str,
        action_type: str,
        summary: str,
        cited_ids: list[str],
        proposed_payload: dict[str, Any] | None = None,
    ) -> ActionTicket:
        """Create a proposal ticket strictly in PENDING_APPROVAL state."""
        cleaned_citations = list(
            dict.fromkeys(c.strip() for c in cited_ids if isinstance(c, str) and c.strip())
        )
        if not cleaned_citations:
            raise ValueError(
                "cited_ids must contain at least one non-empty evidence ID "
                "(e.g., deploy_id, log_id, or chunk_id)."
            )
        clean_summary = summary.strip()
        if not clean_summary:
            raise ValueError("summary must be non-empty.")

        ticket_id = f"TKT-{uuid.uuid4().hex[:8].upper()}"
        created_at = utc_now_iso()
        payload = dict(proposed_payload) if proposed_payload is not None else {}
        payload.setdefault("summary", clean_summary)
        payload.setdefault("action_type", action_type)

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT INTO action_tickets (
                    ticket_id, incident_id, action_type, proposed_payload_json,
                    rationale, cited_ids_json, status, reviewer_note, created_at, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'PENDING_APPROVAL', NULL, ?, NULL)
                """,
                (
                    ticket_id,
                    incident_id.strip(),
                    action_type.strip(),
                    json.dumps(payload, ensure_ascii=False),
                    clean_summary,
                    json.dumps(cleaned_citations, ensure_ascii=False),
                    created_at,
                ),
            )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

        return ActionTicket(
            ticket_id=ticket_id,
            incident_id=incident_id.strip(),
            action_type=action_type.strip(),
            proposed_payload=payload,
            rationale=clean_summary,
            cited_ids=cleaned_citations,
            status="PENDING_APPROVAL",
            reviewer_note=None,
            created_at=created_at,
            decided_at=None,
        )

    def transition(
        self,
        ticket_id: str,
        target_status: Literal["APPROVED", "REJECTED"],
        reviewer_note: str = "",
    ) -> ActionTicket:
        """Transition a PENDING_APPROVAL ticket to APPROVED or REJECTED exactly once."""
        if target_status not in ("APPROVED", "REJECTED"):
            raise InvalidTransitionError(
                f"Target status must be 'APPROVED' or 'REJECTED', got {target_status!r}."
            )
        decided_at = utc_now_iso()
        note = reviewer_note.strip() or None

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM action_tickets WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
            if row is None:
                raise TicketNotFoundError(f"Action ticket '{ticket_id}' not found.")

            current_status = str(row["status"])
            allowed = ALLOWED_TRANSITIONS.get(current_status, frozenset())
            if target_status not in allowed:
                raise InvalidTransitionError(
                    f"Cannot transition ticket '{ticket_id}' from '{current_status}' "
                    f"to '{target_status}'. Decided tickets are immutable."
                )

            cursor = conn.execute(
                """
                UPDATE action_tickets
                SET status = ?, reviewer_note = ?, decided_at = ?
                WHERE ticket_id = ? AND status = 'PENDING_APPROVAL'
                """,
                (target_status, note, decided_at, ticket_id),
            )
            if cursor.rowcount != 1:
                raise InvalidTransitionError(
                    f"Ticket '{ticket_id}' was already transitioned concurrently."
                )

            updated = conn.execute(
                "SELECT * FROM action_tickets WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
            conn.execute("COMMIT")
            return _row_to_ticket(updated)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def approve(self, ticket_id: str, reviewer_note: str = "") -> ActionTicket:
        """Approve a PENDING_APPROVAL ticket."""
        return self.transition(ticket_id, "APPROVED", reviewer_note=reviewer_note)

    def reject(self, ticket_id: str, reviewer_note: str = "") -> ActionTicket:
        """Reject a PENDING_APPROVAL ticket."""
        return self.transition(ticket_id, "REJECTED", reviewer_note=reviewer_note)

    def get_ticket(self, ticket_id: str) -> ActionTicket | None:
        """Return a single ticket by ID, or None if not present."""
        if not self.db_path.exists():
            return None
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM action_tickets WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
            return _row_to_ticket(row) if row is not None else None
        finally:
            conn.close()

    def list_tickets(
        self,
        *,
        incident_id: str | None = None,
        status: TicketStatus | None = None,
    ) -> list[ActionTicket]:
        """List tickets ordered newest-first with optional incident/status filters."""
        if not self.db_path.exists():
            return []
        clauses: list[str] = []
        params: list[Any] = []
        if incident_id:
            clauses.append("incident_id = ?")
            params.append(incident_id)
        if status:
            clauses.append("status = ?")
            params.append(status)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        conn = self._connect()
        try:
            rows = conn.execute(
                f"""
                SELECT * FROM action_tickets
                {where_sql}
                ORDER BY created_at DESC, rowid DESC
                """,
                params,
            ).fetchall()
            return [_row_to_ticket(r) for r in rows]
        finally:
            conn.close()
