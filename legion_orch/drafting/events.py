"""Drafting events on the change stream (docs/drafting-workspace 11 § Event stream).

Every committed draft change, lock, focus and turn state becomes one or more named events with an
id ``<epoch>:<seq>``: ``epoch`` names this controller process, ``seq`` counts per change. The last
``RING`` events of each change are kept in memory, so a browser reconnecting with
``Last-Event-ID`` gets what it missed; one from another epoch (a restart) or older than the ring
gets a fresh ``drafts_snapshot`` instead. Payloads carry what the UI needs to patch its state
without another GET (``doc_changed`` has the changed sections' content).
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from typing import Any

from .model import INTERVIEW, DraftError, ulid
from .store import DraftStore, Lock, _now_iso

RING = 1000
# record kinds that change a document's sections (doc_changed)
DOC_KINDS = {"section_set", "section_edited", "section_cleared", "block_added", "block_retired",
             "block_retitled", "doc_retitled", "schema_migrated", "doc_restored", "doc_created",
             "block_restored"}
WHOLE_DOC = {"block_added", "block_retired", "block_retitled", "block_restored", "doc_retitled",
             "schema_migrated", "doc_restored", "doc_created"}
COMMENT_KINDS = {"comment_added", "comment_replied", "comment_resolved", "comment_reopened"}
TURN_STATES = ("waking", "started", "progress", "finished", "failed")

Event = tuple[str, str, dict]          # (id, name, data)


class DraftEvents:
    """The drafting event log of every change. Installs itself on the store's hooks; the
    controller wakes the SSE streams through ``notify``."""

    def __init__(self, store: DraftStore, *, interview: Any = None, feedback: Any = None,
                 history: Any = None, notify: Callable[[], None] = lambda: None, ring: int = RING,
                 epoch: str | None = None):
        self.store, self.interview, self.feedback = store, interview, feedback
        self.history = history
        self.notify, self.ring = notify, ring
        self.epoch = epoch or ulid("")[:10].lower()
        self._log: dict[str, deque[Event]] = {}
        self._seq: dict[str, int] = {}
        self._index: dict[str, str] = {}       # change -> the doc_index last sent (dedupe)
        self._mu = threading.RLock()
        store.on_change.append(self._changed)
        store.on_lock.append(self._lock)
        store.on_focus.append(self._focus)

    # ====================================================================== the log
    def emit(self, change: str, name: str, data: dict) -> str:
        with self._mu:
            seq = self._seq.get(change, 0) + 1
            self._seq[change] = seq
            eid = f"{self.epoch}:{seq}"
            self._log.setdefault(change, deque(maxlen=self.ring)).append((eid, name, data))
        self.notify()
        return eid

    def last_id(self, change: str) -> str:
        return f"{self.epoch}:{self._seq.get(change, 0)}"

    def after(self, change: str, last_id: str | None) -> list[Event] | None:
        """The events after ``last_id``; None when they can't be replayed (no id, another
        epoch, older than the ring): the caller sends a snapshot."""
        epoch, _, n = (last_id or "").partition(":")
        if epoch != self.epoch or not n.isdigit():
            return None
        seen = int(n)
        with self._mu:
            log = list(self._log.get(change, ()))
            current = self._seq.get(change, 0)
        if seen > current:
            return None
        if seen == current:
            return []
        first = int(log[0][0].split(":")[1]) if log else current + 1
        if seen + 1 < first:
            return None
        return [e for e in log if int(e[0].split(":")[1]) > seen]

    # ==================================================================== snapshot
    def snapshot(self, change: str, doc: str | None = None) -> dict | None:
        """Everything the drafts view starts from (11): the overview, the open document,
        live locks and focus, the open questions, the open comment threads and feedback."""
        s = self.store
        with s.lock:
            try:
                ov = s.overview(change)
            except DraftError:
                return None
            out: dict[str, Any] = {"overview": ov, "locks": self.locks(change),
                                   "comments": s.comments_list(change, "open")}
            if doc:
                try:
                    out["doc"] = s.read(change, doc)
                except DraftError:
                    out["doc"] = None
            if self.interview is not None:
                out["questions"] = self.interview.read(change)["questions"]
            if self.feedback is not None:
                out["feedback"] = self.feedback.list(change, status=None)
            return out

    def locks(self, change: str) -> list[dict]:
        s = self.store
        now = s.clock()
        return [lk.to_dict() for (c, _, _), lk in list(s.locks.items())
                if c == change and lk.expires_at > now]

    # ===================================================================== sources
    def _changed(self, change: str, records: list[dict]) -> None:
        if not records:
            return
        client = getattr(self.store, "committing_client", None)
        extra = {"client_id": client} if client else {}
        by_doc: dict[str, list[dict]] = {}
        for r in records:
            k = r["kind"]
            if r["doc"] and (k in DOC_KINDS or r["doc"] == INTERVIEW):
                by_doc.setdefault(r["doc"], []).append(r)
        for doc, recs in by_doc.items():
            if doc == INTERVIEW:
                self._questions(change, recs)
            else:
                self._doc_changed(change, doc, recs, extra)
        threads: set[str] = set()
        for r in records:
            k = r["kind"]
            if k in COMMENT_KINDS:
                thread = (r["detail"] or {}).get("thread")
                if thread not in threads:
                    threads.add(thread)
                    self._comment(change, r, added=any(
                        x["kind"] == "comment_added" and (x["detail"] or {}).get("thread") == thread
                        for x in records))
            elif k == "activity":
                self.emit(change, "activity", {
                    "text": r["after"], "doc": r["doc"], "section": r["section"],
                    "actor": r["actor"], "at": r["at"], "turn_id": r["actor"].get("turn_id")})
            elif k.startswith("feedback_"):
                self._feedback(change, r)
        stages = {(r["detail"] or {}).get("stage") for r in records if r["kind"].startswith("stage_")}
        if stages - {None}:
            ov = self.store.overview(change)
            for st in ov["stages"]:
                if st["stage"] in stages:
                    self.emit(change, "stage_state", st)
        self._doc_index(change)

    def _doc_changed(self, change: str, doc: str, recs: list[dict], extra: dict) -> None:
        s = self.store
        try:
            rec = s._doc(change, doc)
        except DraftError:                     # deleted: the index says so
            return
        whole = any(r["kind"] in WHOLE_DOC for r in recs)
        keys = None if whole else sorted({r["section"] for r in recs if r["section"]}
                                         & set(s.keys(rec)))
        view = s.read(change, doc, keys)
        self.emit(change, "doc_changed", {
            "doc": doc, "title": view["title"], "rev": view["rev"], "changes": recs,
            "sections": view["sections"], "whole": whole, "blocks": view["blocks"],
            "issues": view["issues"], "progress": view["progress"]} | extra)

    def _questions(self, change: str, recs: list[dict]) -> None:
        if self.interview is None:
            return
        qs = self.interview.questions(change)
        for qid in dict.fromkeys(r["section"] for r in recs if r["section"]):
            q = qs.get(qid)
            if q is None:
                continue
            added = any(r["section"] == qid and r["kind"] == "question_asked" for r in recs)
            self.emit(change, "question_added" if added else "question_changed", {"question": q})

    def _comment(self, change: str, r: dict, added: bool) -> None:
        thread = (r["detail"] or {}).get("thread")
        found = [t for t in self.store.comments_list(change, None) if t["thread"] == thread]
        if found:
            self.emit(change, "comment_added" if added else "comment_changed", {"thread": found[0]})

    def _feedback(self, change: str, r: dict) -> None:
        if self.feedback is None:
            return
        path = (r["detail"] or {}).get("path")
        for f in self.feedback.list(change, status=None):
            if f["path"] == path:
                self.emit(change, "feedback_changed", {"feedback": f})

    def _doc_index(self, change: str) -> None:
        ov = self.store.overview(change)
        index = {"documents": ov["documents"], "stages": ov["stages"],
                 "open_comments": ov["open_comments"], "rev": ov["rev"]}
        key = json.dumps({k: v for k, v in index.items() if k != "rev"}, sort_keys=True)
        if self._index.get(change) != key:
            self._index[change] = key
            self.emit(change, "doc_index", index)

    def _lock(self, change: str, doc: str, section: str, lock: Lock | None) -> None:
        self.emit(change, "lock_changed", {"doc": doc, "section": section}
                  | ({"holder": lock.holder.to_dict(), "client_id": lock.client_id,
                      "expires_at": _now_iso(lock.expires_at)} if lock else {}))

    def _focus(self, change: str, doc: str, section: str, turn_id: str | None, until: float) -> None:
        self.emit(change, "focus_changed", {"doc": doc, "section": section, "turn_id": turn_id,
                                            "until": _now_iso(until)})

    def turn_state(self, change: str, stage: str | None, ticket: str | None,
                   turn_id: str | None, state: str, message: str | None = None) -> None:
        """Legion's turn states for the drafts view (Q49): waking, started, progress, finished,
        failed. The stage or its ticket identifies whose turn it is. A finished turn carries
        its summary (10 § Turn summaries)."""
        assert state in TURN_STATES
        try:
            stages = self.store._stages(change)
        except DraftError:
            return
        if stage is None:
            stage = next((s for s, r in stages.items() if r["ticket_id"] == ticket), None)
            if stage is None:
                return
        elif ticket is None and stage in stages:
            ticket = stages[stage]["ticket_id"]
        data = {"stage": stage, "ticket": ticket, "turn_id": turn_id, "state": state,
                "message": message, "at": _now_iso(time.time())}
        if state == "finished" and turn_id and self.history is not None:
            data["summary"] = self.history.turn_summary(change, turn_id)
        self.emit(change, "turn_state", data)


def sse_lines(events: Iterable[Event]) -> str:
    return "".join(f"id: {eid}\nevent: {name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"
                   for eid, name, data in events)
