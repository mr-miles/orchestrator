"""Feedback between stages (docs/drafting-workspace/03 § 7, 05 § Feedback, R3).

Intake, the planner, the critic and the people signing off find things a stage got wrong. Their
finding is written into the **document store** as a ``feedback`` document, and the stage it
concerns is relaunched: its agent reads the points, asks the person what needs deciding, fixes
the document, and marks each point addressed. The stage can't be finalised while a point is open.

This module keeps the drafting side: the feedback document's markdown, the record of which
points are addressed (``draft_feedback``), and the stage's Finalise blockers. Writing to the
store and relaunching the stage are the engine's (``publish`` callback, M4).
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from .model import STAGES, Actor, DraftError
from .store import DraftStore, _now_iso, _Tx

SCHEMA = """
CREATE TABLE IF NOT EXISTS draft_feedback (
  change TEXT NOT NULL, path TEXT NOT NULL, record TEXT NOT NULL, PRIMARY KEY (change, path));
"""
SOURCES = ("intake", "planner", "critic", "H-0", "H-1", "H-E1")
MAX_POINTS = 20

# (change, path, content) -> the stored version, written into the document store (M4)
Publish = Callable[[str, str, str], Any]

_CODE = re.compile(r"(`+)(?:.+?)\1")


def _as_text(text: str) -> str:
    """A point is one line of the feedback schema's inline markdown: a finding that names
    ``<shift_id>`` or ``![x](y)`` outside a code span stays text instead of becoming HTML or
    an image, which the schema refuses (and the stage would never hear the finding)."""
    out, at = [], 0
    for m in _CODE.finditer(text):
        out += [_plain(text[at:m.start()]), m.group(0)]
        at = m.end()
    return "".join(out + [_plain(text[at:])])


def _plain(t: str) -> str:
    return re.sub(r"!(?=\[)", r"\\!", re.sub(r"<(?=[A-Za-z/!?])", r"\\<", t))


def render_feedback_md(stage: str, source: str, points: Iterable[Mapping[str, Any]],
                       origin: str | None = None) -> str:
    """A ``feedback`` document: its points get ids P-1, P-2 …"""
    lines = [f"# Feedback on the {stage} stage", "", "## Stage", "", stage, "", "## From", "",
             source, "", "## Points", ""]
    for n, p in enumerate(points, 1):
        text = _as_text(" ".join(str(p["text"]).split()))
        refs = [r for r in p.get("refs") or [] if r not in text]
        lines.append(f"- **P-{n}** {text}" + (f" (about {', '.join(refs)})" if refs else ""))
    if origin:
        lines += ["", "## Source", "", " ".join(origin.split())]
    return "\n".join(lines) + "\n"


class Feedback:
    def __init__(self, store: DraftStore, publish: Publish | None = None):
        self.store, self.publish = store, publish
        with store.lock:
            store.conn.executescript(SCHEMA)
            store.conn.commit()
        prev = store.stage_extra

        def extra(change: str, stage: str) -> list[dict]:
            return (prev(change, stage) if prev else []) + self.stage_issues(change, stage)
        store.stage_extra = extra

    # ------------------------------------------------------------------------- record
    def _rows(self, change: str) -> list[dict]:
        return [json.loads(r) for (r,) in self.store._q(
            "SELECT record FROM draft_feedback WHERE change=? ORDER BY rowid", change)]

    def received(self, change: str, stage: str, source: str, path: str,
                 points: Iterable[Mapping[str, Any]], actor: Actor | None = None) -> dict:
        """Feedback on ``stage`` was written into the store at ``path``: track its points."""
        if stage not in STAGES or source not in SOURCES:
            raise DraftError("invalid", f"Feedback concerns a stage ({', '.join(STAGES)}) and comes "
                                        f"from one of {', '.join(SOURCES)}.")
        pts = [{"id": f"P-{n}", "text": " ".join(str(p["text"]).split()),
                "refs": list(p.get("refs") or []), "addressed": False, "note": None}
               for n, p in enumerate(points, 1)]
        if not pts:
            raise DraftError("invalid", "Feedback needs at least one point.")
        with self.store.lock:
            rec = {"path": path, "stage": stage, "source": source, "points": pts,
                   "at": _now_iso(self.store.clock())}
            tx = _Tx(self.store, change, actor or Actor("system", "controller"))
            tx.record("feedback_received", None, detail={"stage": stage, "source": source,
                                                         "path": path, "points": len(pts)})
            self.store.conn.execute("INSERT OR REPLACE INTO draft_feedback VALUES (?,?,?)",
                                    (change, path, json.dumps(rec, ensure_ascii=False)))
            self.store._commit(tx)
            return rec

    def list(self, change: str, stage: str | None = None, status: str | None = "open") -> list[dict]:
        out = []
        for f in self._rows(change):
            if stage is not None and f["stage"] != stage:
                continue
            open_ = any(not p["addressed"] for p in f["points"])
            if status == "open" and not open_ or status == "addressed" and open_:
                continue
            out.append(f)
        return out

    def stage_issues(self, change: str, stage: str) -> list[dict]:
        out = []
        for f in self.list(change, stage, "open"):
            n = sum(not p["addressed"] for p in f["points"])
            out.append({"code": "feedback_open", "feedback": f["path"],
                        "message": f"{n} point{'s' if n > 1 else ''} from {f['source']} to deal with."})
        return out

    # -------------------------------------------------------------------------- agent
    def raise_(self, actor: Actor, change: str, stage: str, points: list[Mapping[str, Any]]) -> dict:
        """``feedback_raise``: intake or the planner finds a problem in an earlier, accepted stage.
        Written into the store under the caller's ticket; the engine relaunches that stage."""
        if not actor.is_agent or actor.id not in ("intake", "planner"):
            raise DraftError("agent_only", "Only intake and the planner raise feedback.")
        stages = self.store._stages(change)
        mine = next((s for s in stages.values() if s["ticket_id"] == actor.ticket), None)
        if mine is None:
            raise DraftError("stale_ticket", "This ticket no longer drafts any stage of the change.")
        self.store._state_ok(mine)
        if stage not in STAGES or STAGES.index(stage) >= STAGES.index(mine["stage"]):
            raise DraftError("invalid", "Feedback goes to an earlier stage; ask about your own stage "
                                        "in your own interview.")
        if stages[stage]["state"] != "accepted":
            raise DraftError("invalid", f"The {stage} stage isn't accepted; nothing to reopen.")
        if not points or len(points) > MAX_POINTS:
            raise DraftError("invalid", f"Give 1 to {MAX_POINTS} points.")
        for p in points:
            if not str(p.get("text") or "").strip():
                raise DraftError("invalid", "Each point is one plain sentence.")
        if self.publish is None:
            raise DraftError("unavailable", "Feedback can't be raised here.")
        with self.store.lock:
            n = sum(f["path"].startswith(f"tickets/{actor.ticket}/feedback/")
                    for f in self._rows(change)) + 1
        path = f"tickets/{actor.ticket}/feedback/{n}.md"
        self.publish(change, path, render_feedback_md(stage, actor.id, points))
        rec = self.received(change, stage, actor.id, path, points, actor)
        return {"ok": True, "path": path, "points": [p["id"] for p in rec["points"]],
                "note": "That stage reopens and its agent asks the person; yours waits until it is "
                        "signed again. End your turn."}

    def addressed(self, actor: Actor, change: str, path: str, points: Iterable[str], note: str) -> dict:
        note = " ".join((note or "").split())
        if not note:
            raise DraftError("invalid", "Say in a line what you did about it.")
        with self.store.lock:
            row = self.store._q("SELECT record FROM draft_feedback WHERE change=? AND path=?", change, path)
            if not row:
                raise DraftError("unknown_feedback", f"There is no feedback {path}.")
            f = json.loads(row[0][0])
            st = self.store._stage(change, f["stage"])
            if not actor.is_agent or st["ticket_id"] != actor.ticket:
                raise DraftError("stage_readonly", "Only the stage's own agent addresses its feedback.")
            self.store._state_ok(st)
            want = set(points)
            if unknown := want - {p["id"] for p in f["points"]}:
                raise DraftError("invalid", f"No such points: {', '.join(sorted(unknown))}.")
            for p in f["points"]:
                if p["id"] in want:
                    p |= {"addressed": True, "note": note}
            tx = _Tx(self.store, change, actor)
            rev = tx.record("feedback_addressed", None, detail={"path": path, "points": sorted(want),
                                                                "note": note})
            self.store.conn.execute("INSERT OR REPLACE INTO draft_feedback VALUES (?,?,?)",
                                    (change, path, json.dumps(f, ensure_ascii=False)))
            self.store._commit(tx)
            return {"ok": True, "rev": rev}

