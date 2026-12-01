"""The drafting workspace as Legion's engine sees it (docs/drafting-workspace/03, 06 § Stage states).

* :meth:`DraftingLink.opened` – a drafting ticket entered ``drafting`` (the hold, 03 § 2): its
  stage opens, or comes back to the user. A rejected sign-off's or the critic's findings are
  stored as feedback (R3); a publish that kept failing leaves a plain note.
* :meth:`DraftingLink.sync` – on every save, each stage's state follows its ticket.
* :meth:`DraftingLink.finalisable` – Finalise: the stage must be complete; the stage freezes and
  the caller releases the hold (``Runner.finalise``), which starts the publish run.
* :meth:`DraftingLink.render_problems` – the publish-render guard (03 § 5).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .feedback import Feedback, render_feedback_md
from .interview import Interview
from .model import DraftError
from .publish import check_render
from .store import DraftStore

STAGE_OF_TYPE = {"agent:explorer": "intent", "agent:intake": "requirements", "agent:planner": "spec"}
FEEDBACK_SOURCE = {"H-0": "H-0", "H-1": "H-1", "H-E1": "H-E1", "critique": "critic"}

# ticket status -> stage state (06 § Stage states)
STATE_OF_STATUS = {"drafting": "drafting", "working": "publishing", "paused": "publishing",
                   "waiting": "publishing", "checking": "awaiting_signoff", "merging": "accepted",
                   "passed": "accepted"}

# (change, path relative to the change, content) -> writes it into the document store
Write = Callable[[str, str, str], Any]


class DraftingLink:
    def __init__(self, store: DraftStore, interview: Interview | None = None,
                 feedback: Feedback | None = None, write: Write | None = None):
        self.store, self.interview, self.feedback, self.write = store, interview, feedback, write
        # (change, stage, trigger, detail): wakes the stage's agent (turns.py)
        self.on_event: Callable[[str, str, str, str | None], None] = lambda *a: None
        # (change, stage, ticket, turn_id, state, message): a drafting run's progress (11)
        self.on_turn: Callable[..., None] = lambda *a, **k: None

    @staticmethod
    def stage_of(ticket: Any) -> str | None:
        return STAGE_OF_TYPE.get(getattr(ticket, "type", ""))

    def opened(self, change: str, goal: str, ticket: Any, findings: tuple[str, ...] = (),
               source: str | None = None) -> None:
        stage = self.stage_of(ticket)
        if stage is None:
            return
        self.store.create_workspace(change, goal)
        st = self.store._stage(change, stage)
        if st["state"] == "not_started" or st["ticket_id"] != ticket.id:
            self.store.open_stage(change, stage, ticket.id)
            if st.get("reopening"):
                self.store.set_stage(change, stage, reopening=False)
        elif st["state"] != "drafting":
            self.store.set_stage(change, stage, state="drafting")
        if stage == "spec":
            self.sync_delta_specs(change)
        if not findings:
            self.on_event(change, stage, "stage_opened", None)
            return
        if source in FEEDBACK_SOURCE and self.feedback is not None:
            n = len(self.feedback._rows(change)) + 1
            path = f"tickets/{ticket.id}/feedback/{source}-{n}.md"
            points = [{"text": f} for f in findings]
            if self.write is not None:
                self.write(change, path, render_feedback_md(stage, FEEDBACK_SOURCE[source], points))
            self.feedback.received(change, stage, FEEDBACK_SOURCE[source], path, points)
            self.on_event(change, stage, "feedback", source)
        else:
            reason = "; ".join(findings)[:500]
            self.store.set_stage(change, stage, note=f"Publishing didn't work: {reason}. "
                                                    "Your drafts are unchanged.")

    def sync_delta_specs(self, change: str) -> dict | None:
        """The spec stage's delta-spec drafts follow the signed requirements' live blocks."""
        signed = self.store.signed(change)
        text = signed.content("requirements") if signed is not None else None
        rules = self.store.schemas.get("requirements").rules
        if text is None or rules is None:
            return None
        live = [(b.id, b.title) for b in rules.parse(text).blocks]
        return self.store.sync_delta_specs(change, live)

    def freeze_after(self, change: str, stage: str) -> None:
        """An earlier stage reopened: every later stage that has started waits (06)."""
        names = list(self.store._stages(change))
        self.store.set_stage(change, stage, reopening=True)    # until its new ticket opens
        for name in names[names.index(stage) + 1:]:
            st = self.store._stage(change, name)
            if st["state"] != "not_started":
                self.store.set_stage(change, name, state="frozen", needs_review=True)

    def unfreeze_after(self, change: str, stage: str) -> None:
        names = list(self.store._stages(change))
        self.store.set_stage(change, stage, reopening=False)
        for name in names[names.index(stage) + 1:]:
            if self.store._stage(change, name)["state"] == "frozen":
                self.store.set_stage(change, name, state="thawing")

    def sync(self, change: str, tickets: Mapping[str, Any]) -> None:
        """Each opened stage's state follows its current ticket (06 § Stage states). A frozen
        stage thaws once every earlier stage is accepted again: it follows its ticket, keeps
        ``needs_review``, and its agent hears ``upstream_changed``."""
        try:
            stages = self.store._stages(change)
        except DraftError:
            return
        accepted = True
        for name, st in stages.items():
            x = tickets.get(st["ticket_id"]) if st["ticket_id"] else None
            if st["state"] == "frozen" and accepted:
                st = self.store.set_stage(change, name, state="thawing")
                if x is not None and str(x.status) == "drafting":
                    self.on_event(change, name, "upstream_changed", None)
            stage_accepted = not st.get("reopening") and (st["state"] == "accepted" or (
                x is not None and STATE_OF_STATUS.get(str(x.status)) == "accepted"))
            accepted = accepted and stage_accepted
            if x is None or st["state"] == "frozen":
                continue
            want = STATE_OF_STATUS.get(str(x.status))
            if want is None or want == st["state"]:
                continue
            extra: dict[str, Any] = {"state": want}
            if want == "awaiting_signoff":
                extra["published_rev"] = self.store._rev(change)
                extra["note"] = None
            if want == "accepted" and st["state"] == "awaiting_signoff":    # signed again
                extra["needs_review"] = False
            self.store.set_stage(change, name, **extra)

    def attention(self, change: str) -> list[dict]:
        """What needs the person in the stages being drafted (03 § 9): questions waiting, open
        feedback, a stage ready to finalise, the agent's replies to their comments."""
        out: list[dict] = []
        try:
            stages = self.store._stages(change)
        except DraftError:
            return out
        qs = list(self.interview.questions(change).values()) if self.interview else []
        for name, st in stages.items():
            if st["state"] != "drafting":
                continue
            base = {"ticket": st["ticket_id"], "blocking": True}
            waiting = [q for q in qs if q["stage"] == name and q["status"] == "open"]
            if waiting:
                n = len(waiting)
                out.append(base | {"detail": f"{name}:questions",
                                   "title": f"{n} question{'s' if n > 1 else ''} waiting for you "
                                            f"({name})",
                                   "since": min(q["asked_at"] for q in waiting)})
            for f in (self.feedback.list(change, name) if self.feedback else []):
                out.append(base | {"detail": f"{name}:feedback:{f['path']}",
                                   "title": f"Sent back ({name}): from {f['source']}",
                                   "reason": "; ".join(p["text"] for p in f["points"]),
                                   "since": f["at"]})
            if not waiting and self.store.stage_check(change, name)["complete"]:
                out.append(base | {"detail": f"{name}:ready", "title": f"Ready to finalise ({name})",
                                   "since": str(st.get("published_rev") or 0)})
        for t in self.store.comments_list(change):
            last = t["messages"][-1]
            if last["actor"]["kind"] == "agent":
                out.append({"ticket": None, "blocking": False,
                            "detail": f"comment:{t['thread']}:{len(t['messages'])}",
                            "title": "The agent replied to your comment", "reason": last["text"],
                            "since": last["at"]})
        return out

    def finalisable(self, change: str, stage: str) -> str:
        """Check a stage may be finalised; freeze it. Returns the ticket to release."""
        with self.store.lock:
            st = self.store._stage(change, stage)
            if st["state"] != "drafting":
                raise DraftError("stage_readonly", f"The {stage} stage isn't being drafted.")
            check = self.store.stage_check(change, stage)
            if not check["complete"]:
                raise DraftError("stage_incomplete", "The stage isn't finished yet.",
                                 {"issues": check["issues"]})
            self.store.set_stage(change, stage, state="publishing", note=None)
            return st["ticket_id"]

    def unfreeze(self, change: str, stage: str) -> None:
        """Finalise failed to release the hold: the stage goes back to drafting."""
        self.store.set_stage(change, stage, state="drafting")

    def render_problems(self, change: str, ticket: Any, attested: Mapping[str, str]) -> list[str]:
        """The publish-render guard: ``attested`` maps paths relative to the change to the
        sha256 of the attested version."""
        stage = self.stage_of(ticket)
        if stage is None:
            return []
        st = self.store._stage(change, stage)
        return [f"G-PR1: {v}" for v in check_render(st.get("render"), attested)]
