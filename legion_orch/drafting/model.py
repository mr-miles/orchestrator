"""Drafting: actors, refusals and the stage and document vocabulary
(docs/drafting-workspace/06-draft-model.md)."""
from __future__ import annotations

import hashlib
import os
import time
from dataclasses import asdict, dataclass
from typing import Any

from ..store.mdrules import normalise

STAGES = ("intent", "requirements", "spec")
STAGE_STATES = ("not_started", "drafting", "publishing", "awaiting_signoff", "accepted", "frozen")
MODES = ("explore", "draft_first")
DRAFTING_ROLES = ("explorer", "intake", "planner")

# the draft documents each stage opens with, and their schemas (by document type). ``specs/REQ-n``
# drafts are added by the delta-spec sync (M4).
STAGE_DOCS: dict[str, tuple[str, ...]] = {
    "intent": ("intent",),
    "requirements": ("requirements", "risk"),
    "spec": ("spec", "oracle", "environment", "tickets"),
}
DOC_SCHEMAS = {"intent": "intent", "requirements": "requirements", "risk": "risk",
               "spec": "spec", "oracle": "oracle", "environment": "environment",
               "tickets": "json", "notes": "markdown"}
DEFAULT_TITLES = {"intent": "Intent", "requirements": "Requirements", "risk": "Risk",
                  "spec": "Spec", "oracle": "Oracle", "environment": "Environment",
                  "tickets": "Tickets", "notes": "Notes", "interview": "Interview"}
DELTA_SPEC_SCHEMA = "delta-spec"
NOTES = "notes"
INTERVIEW = "interview"
CONTENT = "content"                 # the one section of JSON documents and notes

LOCK_TTL_S = 120                    # a lock expires 2 minutes after its last renewal
FOCUS_TTL_S = 60


def doc_schema(doc: str) -> str:
    if doc.startswith("specs/"):
        return DELTA_SPEC_SCHEMA
    return DOC_SCHEMAS[doc]


def section_hash(content: str) -> str:
    """First 8 hex of sha256 of the normalised content; "" for an empty section."""
    text = normalise(content).strip("\n")
    return hashlib.sha256(text.encode()).hexdigest()[:8] if text.strip() else ""


_B32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def ulid(prefix: str) -> str:
    """A sortable unique id (ULID layout: 48-bit ms time + 80 random bits)."""
    n = (int(time.time() * 1000) << 80) | int.from_bytes(os.urandom(10), "big")
    return prefix + "".join(_B32[(n >> (5 * i)) & 31] for i in reversed(range(26)))


@dataclass(frozen=True)
class Actor:
    """Who acts: the user (``id`` = the name Legion records as approver) or an agent (``id`` =
    its role, with the ticket, turn and tool call)."""
    kind: str                       # user | agent
    id: str
    ticket: str | None = None       # agent: the ticket its token belongs to
    turn_id: str | None = None
    call_id: str | None = None
    client_id: str | None = None    # user: the browser tab

    @property
    def is_agent(self) -> bool:
        return self.kind == "agent"

    def ref(self) -> str:
        """The one-string form: ``user:<id>`` or ``agent:<role>``."""
        return f"{self.kind}:{self.id}"

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None and k != "client_id"}

    @staticmethod
    def user(name: str, client_id: str | None = None) -> Actor:
        return Actor("user", name or "operator", client_id=client_id)

    @staticmethod
    def agent(role: str, ticket: str, turn_id: str | None = None,
              call_id: str | None = None) -> Actor:
        return Actor("agent", role, ticket=ticket, turn_id=turn_id, call_id=call_id)


class DraftError(Exception):
    """A refused operation. ``code`` is for programs (07 § Errors); ``message`` is plain
    language, safe to show; ``data`` lets the caller recover without another read."""

    def __init__(self, code: str, message: str, data: dict[str, Any] | None = None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data or {}

    def to_dict(self) -> dict:
        return {"ok": False, "error": {"code": self.code, "message": self.message,
                                       "data": self.data}}
