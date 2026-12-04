"""The draft store: documents, sections, ids, locks, the change log, completeness and progress
(docs/drafting-workspace/06, 07, 10).

Drafts are where editing happens; Legion's document store stays the published record. Every
write – the agent's tools and the user's REST saves alike – goes through one path:

1. who may write here: the stage's state and current ticket, agent-only sections, the
   interview, JSON documents (06 § Who may write what);
2. the section lock (a user's open editor, per browser tab) and the version guard (``if_hash``,
   or an exact find-and-replace);
3. ids: list items without an id get the next one, existing ids are kept, removed ones retired
   and never reused; removing what the user wrote last needs their confirmation;
4. validation at the valid level, for the sections written, against the schema version the
   draft is pinned to;
5. one transaction: the new content, the workspace ``rev``, and one change record per change.

The store shares the document store's SQLite connection and lock (as :class:`.StateTables`
does). Locks and agent focus are in memory: a restart drops them.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from ..store.mdrules import (
    COMPLETE,
    INCOMPLETE,
    VALID,
    Issue,
    MarkdownRules,
    Resolved,
    Resolver,
    normalise,
    resolved_from,
)
from ..store.schemas import SchemaRegistry
from .model import (
    CONTENT,
    DEFAULT_TITLES,
    FOCUS_TTL_S,
    INTERVIEW,
    LOCK_TTL_S,
    MODES,
    NOTES,
    STAGE_DOCS,
    STAGES,
    Actor,
    DraftError,
    doc_schema,
    section_hash,
    ulid,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS draft_workspaces (
  change TEXT PRIMARY KEY, rev INTEGER NOT NULL, record TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS draft_stages (
  change TEXT NOT NULL, stage TEXT NOT NULL, record TEXT NOT NULL, PRIMARY KEY (change, stage));
CREATE TABLE IF NOT EXISTS draft_docs (
  change TEXT NOT NULL, doc TEXT NOT NULL, record TEXT NOT NULL, PRIMARY KEY (change, doc));
CREATE TABLE IF NOT EXISTS draft_sections (
  change TEXT NOT NULL, doc TEXT NOT NULL, key TEXT NOT NULL, record TEXT NOT NULL,
  PRIMARY KEY (change, doc, key));
CREATE TABLE IF NOT EXISTS draft_changes (
  change TEXT NOT NULL, rev INTEGER NOT NULL, record TEXT NOT NULL, PRIMARY KEY (change, rev));
CREATE INDEX IF NOT EXISTS draft_changes_doc ON draft_changes (change, rev);
CREATE TABLE IF NOT EXISTS draft_comments (
  change TEXT NOT NULL, thread TEXT NOT NULL, record TEXT NOT NULL, PRIMARY KEY (change, thread));
CREATE TABLE IF NOT EXISTS draft_bookmarks (
  change TEXT NOT NULL, viewer TEXT NOT NULL, doc TEXT NOT NULL, seen_rev INTEGER NOT NULL,
  PRIMARY KEY (change, viewer, doc));
"""

MAX_COMMENT_CHARS = 4000
MAX_JSON_CHARS = 200_000


def _now_iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dumps(x: Any) -> str:
    return json.dumps(x, separators=(",", ":"), ensure_ascii=False)


def _canonical(content: str) -> str:
    return normalise(content).strip("\n")


@dataclass
class Lock:
    doc: str
    section: str
    holder: Actor
    client_id: str
    acquired_at: float
    expires_at: float

    def to_dict(self) -> dict:
        return {"doc": self.doc, "section": self.section, "holder": self.holder.to_dict(),
                "expires_at": _now_iso(self.expires_at)}


@dataclass
class Focus:
    doc: str
    section: str
    turn_id: str | None
    until: float


# hooks the interview (M3) and Legion integration (M4) provide
Confirm = Callable[[str, str, str, str], bool]          # (change, question, doc, section) -> yes?
Links = Callable[[str, str, str], list[str]]            # (change, doc, section) -> open question ids


class _Tx:
    """The pending effects of one operation, applied together."""

    def __init__(self, store: DraftStore, change: str, actor: Actor):
        self.store, self.change, self.actor = store, change, actor
        self.rev = store._rev(change)
        self.records: list[dict] = []
        self.sections: dict[tuple[str, str], dict | None] = {}   # None: delete
        self.docs: dict[str, dict] = {}
        self.stages: dict[str, dict] = {}
        self.comments: dict[str, dict] = {}
        self.call_id = actor.call_id or ulid("call_")

    def record(self, kind: str, doc: str | None, section: str | None = None, *,
               before: Any = None, after: Any = None, edits: list | None = None,
               detail: dict | None = None, undo_of: str | None = None) -> int:
        self.rev += 1
        self.records.append({
            "id": ulid("dc_"), "rev": self.rev, "at": _now_iso(self.store.clock()),
            "actor": self.actor.to_dict() | {"call_id": self.call_id}, "doc": doc,
            "section": section, "kind": kind, "before": before, "after": after, "edits": edits,
            "detail": detail} | ({"undo_of": undo_of} if undo_of else {}))
        return self.rev


class DraftStore:
    """All drafts of all changes. Methods take the acting :class:`Actor` and raise
    :class:`DraftError` on refusal; writes return ``{ok, rev, hashes, issues, progress}``."""

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock, schemas: SchemaRegistry, *,
                 clock: Callable[[], float] = time.time, confirm: Confirm | None = None,
                 links: Links | None = None, signed: Callable[[str], Resolver | None] | None = None,
                 doc_schemas: Callable[[str], str] = doc_schema):
        self.conn, self.lock, self.schemas = conn, lock, schemas
        self.clock = clock
        self.confirm = confirm or (lambda change, qid, doc, section: False)
        self.links = links or (lambda change, doc, section: [])
        self.signed = signed or (lambda change: None)      # the change's signed documents (M4)
        self.doc_schemas = doc_schemas
        self.locks: dict[tuple[str, str, str], Lock] = {}
        self.focus_: dict[str, Focus] = {}                  # change -> the agent's focus
        self._rules: dict[str, MarkdownRules] = {}
        self.on_change: list[Callable[[str, list[dict]], None]] = []   # events (M5)
        self.on_lock: list[Callable[[str, str, str, Lock | None], None]] = []
        self.on_focus: list[Callable[[str, str, str, str | None, float], None]] = []
        self.committing_client: str | None = None     # the tab whose change is being announced
        # what else blocks a stage's Finalise: the interview (M3), feedback (M4)
        self.stage_extra: Callable[[str, str], list[dict]] | None = None
        # (doc, data) -> what the engine's own checks will refuse at publish, beyond the
        # schema: e.g. a ticket's work against its role's work schema (G-P1)
        self.json_extra: Callable[[str, Any], list[str]] | None = None
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    # ================================================================= persistence helpers
    def _q(self, sql: str, *args) -> list[tuple]:
        return self.conn.execute(sql, args).fetchall()

    def _rev(self, change: str) -> int:
        row = self._q("SELECT rev FROM draft_workspaces WHERE change=?", change)
        if not row:
            raise DraftError("unknown_change", "There is no drafting workspace for this change.")
        return row[0][0]

    def _stage(self, change: str, stage: str) -> dict:
        row = self._q("SELECT record FROM draft_stages WHERE change=? AND stage=?", change, stage)
        if not row:
            raise DraftError("unknown_stage", f"The {stage} stage hasn't been set up.")
        return json.loads(row[0][0])

    def _stages(self, change: str) -> dict[str, dict]:
        rows = self._q("SELECT stage, record FROM draft_stages WHERE change=?", change)
        found = {s: json.loads(r) for s, r in rows}
        return {s: found[s] for s in STAGES if s in found}

    def _doc(self, change: str, doc: str, *, deleted: bool = False) -> dict:
        row = self._q("SELECT record FROM draft_docs WHERE change=? AND doc=?", change, doc)
        rec = json.loads(row[0][0]) | {"change": change} if row else None
        if rec is None or (rec.get("deleted_rev") is not None and not deleted):
            raise DraftError("unknown_doc", f"There is no document {doc!r} in this workspace.",
                             {"doc": doc})
        return rec

    def _docs(self, change: str) -> list[dict]:
        rows = self._q("SELECT record FROM draft_docs WHERE change=? ORDER BY doc", change)
        return [r | {"change": change} for r in (json.loads(x[0]) for x in rows)
                if r.get("deleted_rev") is None]

    def _sections(self, change: str, doc: str) -> dict[str, dict]:
        rows = self._q("SELECT key, record FROM draft_sections WHERE change=? AND doc=?", change, doc)
        return {k: json.loads(r) for k, r in rows}

    def rules_of(self, rec: Mapping) -> MarkdownRules | None:
        """The structured rules a draft is pinned to (its stored rule file), or None."""
        body = rec.get("rules")
        if not body:
            return None
        sha = rec["schema_sha"]
        if sha not in self._rules:
            self._rules[sha] = MarkdownRules(rec["schema"], body)
        return self._rules[sha]

    def _commit(self, tx: _Tx) -> None:
        c = tx.change
        try:
            for doc, rec in tx.docs.items():
                self.conn.execute("INSERT OR REPLACE INTO draft_docs VALUES (?,?,?)", (c, doc, _dumps(rec)))
            for (doc, key), rec in tx.sections.items():
                if rec is None:
                    self.conn.execute("DELETE FROM draft_sections WHERE change=? AND doc=? AND key=?",
                                      (c, doc, key))
                else:
                    self.conn.execute("INSERT OR REPLACE INTO draft_sections VALUES (?,?,?,?)",
                                      (c, doc, key, _dumps(rec)))
            for st, rec in tx.stages.items():
                self.conn.execute("INSERT OR REPLACE INTO draft_stages VALUES (?,?,?)", (c, st, _dumps(rec)))
            for th, rec in tx.comments.items():
                self.conn.execute("INSERT OR REPLACE INTO draft_comments VALUES (?,?,?)",
                                  (c, th, _dumps(rec)))
            for r in tx.records:
                self.conn.execute("INSERT INTO draft_changes VALUES (?,?,?)", (c, r["rev"], _dumps(r)))
            self.conn.execute("UPDATE draft_workspaces SET rev=? WHERE change=?", (tx.rev, c))
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise
        outer, self.committing_client = self.committing_client, tx.actor.client_id
        try:
            for fn in self.on_change:
                fn(c, tx.records)
        finally:
            self.committing_client = outer

    # ======================================================================= set-up
    def create_workspace(self, change: str, goal: str = "") -> None:
        """A change's workspace, with its shared notes. Idempotent."""
        with self.lock:
            if self._q("SELECT 1 FROM draft_workspaces WHERE change=?", change):
                return
            self.conn.execute("INSERT INTO draft_workspaces VALUES (?,?,?)",
                              (change, 0, _dumps({"goal": goal})))
            self.conn.commit()
            tx = _Tx(self, change, Actor("system", "controller"))
            for st in STAGES:
                tx.stages[st] = {"stage": st, "state": "not_started", "mode": None,
                                 "ticket_id": None, "needs_review": False, "agent_seen_rev": 0,
                                 "render": None}
            self._new_doc(tx, NOTES, None, "Notes")
            self._commit(tx)

    def workspaces(self) -> list[str]:
        """Every change with a drafting workspace."""
        with self.lock:
            return [c for (c,) in self._q("SELECT change FROM draft_workspaces ORDER BY rowid")]

    def open_stage(self, change: str, stage: str, ticket: str, mode: str | None = None,
                   titles: Mapping[str, str] | None = None) -> dict:
        """The stage's ticket entered ``drafting`` (03 § 2): create its documents and accept
        writes. Re-opening (a Reopen's new ticket) keeps the drafts and migrates them."""
        if mode is not None and mode not in MODES:
            raise DraftError("invalid", f"mode must be one of {MODES}")
        with self.lock:
            st = self._stage(change, stage)
            tx = _Tx(self, change, Actor("system", "controller"))
            existing = {d["doc"] for d in self._docs(change)}
            for doc in STAGE_DOCS[stage]:
                if doc not in existing:
                    self._new_doc(tx, doc, stage, (titles or {}).get(doc))
            first = st["state"] == "not_started"
            st = st | {"state": "drafting", "ticket_id": ticket, "mode": mode or st["mode"] or "explore"}
            tx.stages[stage] = st
            tx.record("stage_opened" if first else "stage_reopened", None,
                      detail={"stage": stage, "ticket": ticket, "mode": st["mode"]})
            self._commit(tx)
        if not first:
            self.migrate(change, stage)
        return st

    def set_stage(self, change: str, stage: str, **changes: Any) -> dict:
        """Legion-driven stage changes (state, ticket_id, needs_review, …): M4's mapping of
        ticket outcomes (06 § Stage states)."""
        with self.lock:
            st = self._stage(change, stage) | changes
            tx = _Tx(self, change, Actor("system", "controller"))
            tx.stages[stage] = st
            if "state" in changes:
                tx.record(f"stage_{changes['state']}", None, detail={"stage": stage} | changes)
            self._commit(tx)
            return st

    def set_mode(self, actor: Actor, change: str, stage: str, mode: str) -> dict:
        if mode not in MODES:
            raise DraftError("invalid", f"The mode is one of: {', '.join(MODES)}.")
        if actor.is_agent:
            raise DraftError("user_only", "Only the person chooses the mode.")
        with self.lock:
            st = self._stage(change, stage)
            tx = _Tx(self, change, actor)
            tx.stages[stage] = st | {"mode": mode}
            tx.record("stage_mode_changed", None, before=st["mode"], after=mode, detail={"stage": stage})
            self._commit(tx)
            return tx.stages[stage]

    def add_doc(self, change: str, doc: str, stage: str, title: str | None = None) -> None:
        """A further draft document of a stage (the delta-spec sync adds ``specs/REQ-n``)."""
        with self.lock:
            tx = _Tx(self, change, Actor("system", "controller"))
            self._new_doc(tx, doc, stage, title)
            self._commit(tx)

    def sync_delta_specs(self, change: str, live: list[tuple[str, str]]) -> dict:
        """Delta-spec drafts follow the signed requirements (06 § Stages and documents): a draft
        for each live ``(REQ-n, title)`` that has none, a tombstone for each whose requirement is
        retired, and a tombstoned draft restored, content intact, when its requirement is back."""
        with self.lock:
            rows = self._q("SELECT doc, record FROM draft_docs WHERE change=? AND doc LIKE 'specs/%'",
                           change)
            have = {d: json.loads(r) | {"change": change} for d, r in rows}
            want = {f"specs/{rid}": title for rid, title in live}
            tx = _Tx(self, change, Actor("system", "controller"))
            created, removed, restored = [], [], []
            for doc, title in want.items():
                rec = have.get(doc)
                if rec is None:
                    self._new_doc(tx, doc, "spec", f"{doc[6:]} — {title}")
                    created.append(doc)
                elif rec.get("deleted_rev") is not None:
                    rev = tx.record("doc_restored", doc)
                    tx.docs[doc] = rec | {"deleted_rev": None, "updated_rev": rev}
                    restored.append(doc)
            for doc, rec in have.items():
                if doc not in want and rec.get("deleted_rev") is None:
                    rev = tx.record("doc_deleted", doc, detail={"reason": "requirement retired"})
                    tx.docs[doc] = rec | {"deleted_rev": rev, "updated_rev": rev}
                    removed.append(doc)
            if tx.records:
                self._commit(tx)
            return {"created": created, "removed": removed, "restored": restored}

    def _new_doc(self, tx: _Tx, doc: str, stage: str | None, title: str | None) -> None:
        name = self.doc_schemas(doc)
        sch = self.schemas.get(name)
        kind = "markdown" if sch.rules is not None else "json" if sch.fmt == "json" else "text"
        tx.docs[doc] = {"change": tx.change, "doc": doc, "stage": stage, "schema": name,
                        "schema_sha": sch.sha,
                        "rules": sch.body if sch.rules is not None else None, "kind": kind,
                        "title": title or DEFAULT_TITLES.get(doc) or doc.rsplit("/", 1)[-1],
                        "blocks": [], "retired_ids": [],
                        "created_rev": tx.rev + 1, "updated_rev": tx.rev + 1, "deleted_rev": None}
        tx.record("doc_created", doc, detail={"stage": stage, "schema": name})

    # ======================================================================= permissions
    def _check_write(self, actor: Actor, change: str, rec: dict, key: str | None) -> None:
        """06 § Who may write what, and the stage's state."""
        doc = rec["doc"]
        if doc == INTERVIEW:
            raise DraftError("use_question_tools",
                             "Questions change only through the question tools and answers.")
        stages = self._stages(change)
        if actor.is_agent:
            mine = next((s for s in stages.values() if s["ticket_id"] == actor.ticket), None)
            if mine is None:
                raise DraftError("stale_ticket", "This ticket no longer drafts any stage of the change.")
            if rec["stage"] is not None and rec["stage"] != mine["stage"]:
                raise DraftError("stage_readonly", f"The {rec['stage']} stage is read-only to you.",
                                 {"stage": rec["stage"]})
            self._state_ok(mine)
            return
        if doc == NOTES:
            raise DraftError("agent_only", "The notes are the agent's.")
        if rec["kind"] != "markdown":
            raise DraftError("agent_only", "This document is written by the agent; comment to ask "
                                           "for a change.")
        rules = self.rules_of(rec)
        part = rules.part(key) if rules and key else None
        if part is not None and part.rule.get("author") == "agent":
            raise DraftError("agent_only", f"{part.title} is written by the agent; comment to ask "
                                           "for a change.", {"section": key})
        self._state_ok(stages[rec["stage"]])

    @staticmethod
    def _state_ok(st: dict) -> None:
        state = st["state"]
        if state == "drafting":
            return
        if state == "publishing":
            raise DraftError("stage_publishing", f"The {st['stage']} stage is being published.")
        if state == "frozen":
            raise DraftError("stage_frozen", f"The {st['stage']} stage waits while an earlier stage "
                                             "is revised.")
        raise DraftError("stage_readonly", f"The {st['stage']} stage isn't being drafted.",
                         {"stage": st["stage"], "state": state})

    def _check_lock(self, actor: Actor, change: str, doc: str, key: str) -> None:
        lk = self._live_lock(change, doc, key)
        if lk is None:
            return
        if actor.is_agent or actor.client_id != lk.client_id:
            raise DraftError("section_locked", "Someone is editing this section right now.",
                             lk.to_dict() | {"same_user": (not actor.is_agent
                                                           and actor.id == lk.holder.id)})

    # ======================================================================= locks
    def _live_lock(self, change: str, doc: str, key: str) -> Lock | None:
        lk = self.locks.get((change, doc, key))
        if lk is not None and lk.expires_at <= self.clock():
            del self.locks[(change, doc, key)]
            return None
        return lk

    def lock_acquire(self, actor: Actor, change: str, doc: str, section: str) -> dict:
        """Open an editor: take or renew the section's soft lock for this tab (QL1)."""
        if actor.is_agent or not actor.client_id:
            raise DraftError("invalid", "Locks are taken by a browser tab (client_id).")
        with self.lock:
            rec = self._doc(change, doc)
            self._check_write(actor, change, rec, section)
            self._key(rec, section)
            lk = self._live_lock(change, doc, section)
            if lk is not None and lk.client_id != actor.client_id:
                raise DraftError("section_locked", "This section is being edited elsewhere.",
                                 lk.to_dict() | {"same_user": actor.id == lk.holder.id})
            now = self.clock()
            lk = Lock(doc, section, actor, actor.client_id, lk.acquired_at if lk else now,
                      now + LOCK_TTL_S)
            self.locks[(change, doc, section)] = lk
            for fn in self.on_lock:
                fn(change, doc, section, lk)
            return lk.to_dict()

    def lock_release(self, actor: Actor, change: str, doc: str, section: str) -> dict:
        with self.lock:
            lk = self._live_lock(change, doc, section)
            if lk is not None:
                if lk.client_id != actor.client_id:
                    raise DraftError("section_locked", "Only the tab holding the lock can release it.",
                                     lk.to_dict())
                del self.locks[(change, doc, section)]
                for fn in self.on_lock:
                    fn(change, doc, section, None)
            return {"ok": True}

    def focus(self, actor: Actor, change: str, doc: str, section: str) -> dict:
        """The agent's advisory "writing here" marker (60 s)."""
        with self.lock:
            rec = self._doc(change, doc)
            self._check_write(actor, change, rec, section)
            f = Focus(doc, section, actor.turn_id, self.clock() + FOCUS_TTL_S)
            self.focus_[change] = f
            for fn in self.on_focus:
                fn(change, doc, section, f.turn_id, f.until)
            return {"until": _now_iso(f.until)}

    # ======================================================================= reading
    def _key(self, rec: dict, key: str) -> None:
        """Refuse a section key the document doesn't have."""
        if rec["kind"] == "interview":
            if not self._q("SELECT 1 FROM draft_sections WHERE change=? AND doc=? AND key=?",
                           rec["change"], INTERVIEW, key):
                raise DraftError("unknown_section", f"There is no question {key}.", {"section": key})
            return
        if rec["kind"] != "markdown":
            if key != CONTENT:
                raise DraftError("unknown_section", f"{rec['doc']} has one section, 'content'.",
                                 {"doc": rec["doc"], "section": key})
            return
        rules = self.rules_of(rec)
        part = rules.part(key)
        live_block = "." not in key or key.split(".", 1)[0] in {b["id"] for b in rec["blocks"]}
        if part is None or not live_block:
            raise DraftError("unknown_section", f"{rec['doc']} has no section {key!r}.",
                             {"doc": rec["doc"], "section": key,
                              "sections": self.keys(rec)})

    def keys(self, rec: dict) -> list[str]:
        if rec["kind"] == "interview":
            rows = self._q("SELECT key FROM draft_sections WHERE doc=? AND change=?", INTERVIEW,
                           rec["change"])
            return sorted((k for (k,) in rows), key=lambda k: int(k[2:]))
        if rec["kind"] != "markdown":
            return [CONTENT]
        return self.rules_of(rec).section_keys(b["id"] for b in rec["blocks"])

    def _values(self, change: str, rec: dict, sections: dict | None = None) -> dict[str, str]:
        rows = sections if sections is not None else self._sections(change, rec["doc"])
        return {k: v["content"] for k, v in rows.items() if v is not None}

    def render(self, change: str, doc: str, *, values: Mapping[str, str] | None = None,
               rec: dict | None = None) -> str:
        """The document as it would be published (canonical markdown, or the JSON)."""
        rec = rec or self._doc(change, doc)
        vals = values if values is not None else self._values(change, rec)
        if rec["kind"] != "markdown":
            return vals.get(CONTENT, "")
        return self.rules_of(rec).render(rec["title"], vals,
                                         [(b["id"], b["title"]) for b in rec["blocks"]])

    def resolver(self, change: str) -> Resolver:
        return DraftResolver(self, change, self.signed(change))

    def read(self, change: str, doc: str, sections: Iterable[str] | None = None,
             since_rev: int | None = None) -> dict:
        with self.lock:
            rec = self._doc(change, doc)
            rows = self._sections(change, doc)
            status = self._status(change, rec, rows)
            want = list(sections) if sections is not None else self.keys(rec)
            for k in want:
                self._key(rec, k)
            out = []
            for k in want:
                row = rows.get(k)
                if since_rev is not None and (row is None or row["rev"] <= since_rev):
                    continue
                lk = self._live_lock(change, doc, k)
                out.append({"key": k, "heading": self._heading(rec, k),
                            "content": row["content"] if row else "",
                            "hash": row["hash"] if row else "", "rev": row["rev"] if row else 0,
                            "last_actor": row["last_actor"] if row else None,
                            "status": status["sections"].get(k, "empty"),
                            "linked_questions": self.links(change, doc, k),
                            **({"locked_by": lk.to_dict()} if lk else {})})
            res = {"doc": doc, "title": rec["title"], "rev": self._rev(change),
                   "blocks": rec["blocks"], "sections": out, "issues": status["issues"],
                   "progress": status["progress"]}
            if since_rev is not None:
                res["removed_sections"] = self._removed_since(change, doc, since_rev)
            return res

    def _heading(self, rec: dict, key: str) -> str:
        if rec["kind"] != "markdown":
            return rec["title"] or rec["doc"]
        p = self.rules_of(rec).part(key)
        return p.title if p else key

    def _removed_since(self, change: str, doc: str, rev: int) -> list[str]:
        out = []
        for (r,) in self._q("SELECT record FROM draft_changes WHERE change=? AND rev>?", change, rev):
            c = json.loads(r)
            if c["doc"] == doc and c["kind"] == "block_retired":
                out += c["detail"]["sections"]
        return out

    def schema(self, change: str, doc: str) -> dict:
        rec = self._doc(change, doc)
        return {"doc": doc, "schema": rec["schema"], "rules": rec["rules"] or
                self.schemas.get(rec["schema"]).body}

    def overview(self, change: str) -> dict:
        with self.lock:
            docs = []
            by_stage: dict[str, list[float]] = {}
            for rec in self._docs(change):
                st = self._status(change, rec)
                docs.append({"doc": rec["doc"], "title": rec["title"], "stage": rec["stage"],
                             "status": st["status"], "progress": st["progress"]})
                if rec["stage"]:
                    by_stage.setdefault(rec["stage"], []).append(st["progress"])
            stages = []
            for s, rec in self._stages(change).items():
                ps = by_stage.get(s, [])
                stages.append({k: rec[k] for k in ("stage", "state", "mode", "ticket_id",
                                                   "needs_review")}
                              | {"progress": round(sum(ps) / len(ps), 3) if ps else 0.0})
            f = self.focus_.get(change)
            return {"rev": self._rev(change), "stages": stages, "documents": docs,
                    "open_comments": len(self.comments_list(change)),
                    **({"focus": {"doc": f.doc, "section": f.section, "until": _now_iso(f.until)}}
                       if f and f.until > self.clock() else {})}

    # ===================================================================== completeness
    def _status(self, change: str, rec: dict, rows: dict | None = None) -> dict:
        """Per-section status (missing / empty / open / done), the document's complete-level
        issues, its status and its progress (06 § Validity, completeness and progress)."""
        rows = rows if rows is not None else self._sections(change, rec["doc"])
        vals = self._values(change, rec, rows)
        if rec["kind"] == "interview":
            qs = [json.loads(v) for v in vals.values()]
            live = [q for q in qs if q["status"] != "withdrawn"]
            done = sum(q["status"] in ("settled", "out_of_scope") for q in live)
            return {"sections": {q["id"]: "done" if q["status"] != "open" else "open" for q in qs},
                    "issues": [], "status": "done" if done == len(live) else "draft",
                    "progress": round(done / len(live), 3) if live else 1.0}
        if rec["kind"] != "markdown":
            filled = bool(vals.get(CONTENT, "").strip())
            st = "done" if filled else "missing"
            return {"sections": {CONTENT: st}, "issues": [], "status": st if rec["doc"] != NOTES
                    else "done", "progress": 1.0 if filled or rec["doc"] == NOTES else 0.0}
        rules = self.rules_of(rec)
        text = self.render(change, rec["doc"], values=vals, rec=rec)
        raw = rules.validate(text, level=COMPLETE, sections=(), resolver=self.resolver(change),
                             retired=())
        issues = [i if i.level == INCOMPLETE else
                  Issue(INCOMPLETE, "schema_changed", i.message, i.section, i.line) for i in raw]
        by_section: dict[str, set[str]] = {}
        for i in issues:
            if i.section:
                by_section.setdefault(i.section, set()).add(i.code)
        sections = {}
        for k in self.keys(rec):
            part = rules.part(k)
            filled = bool(vals.get(k, "").strip())
            codes = by_section.get(k, set())
            if not filled:
                sections[k] = "missing" if part.required else "empty"
            elif codes or self.links(change, rec["doc"], k):
                sections[k] = "open"
            else:
                sections[k] = "done"
        required = [k for k in sections if rules.part(k).required]
        res = self.resolver(change)
        applies = [c for c in rules.completeness if c.get("when") != "doc_exists"
                   or res.document((c.get("targets") or c["for_each"])["doc"]) is not None]
        total = len(required) + len(applies) + (1 if rules.repeat_id else 0)
        done = sum(sections[k] == "done" for k in required)
        doc_issues = [i for i in issues if i.section is None]
        done += sum(not any(i.message.startswith(c["message"]) for i in doc_issues)
                    for c in applies)
        if rules.repeat_id:
            done += not any(i.code == "repeat_min" for i in doc_issues)
        progress = round(done / total, 3) if total else 1.0
        complete = done == total and all(v != "open" for v in sections.values())
        return {"sections": sections, "issues": [i.to_dict() for i in issues],
                "status": "done" if complete else "draft", "progress": progress}

    def stage_check(self, change: str, stage: str,
                    extra: Callable[[str, str], list[dict]] | None = None) -> dict:
        """What still blocks Finalise, in plain words. ``extra``: issues the interview and
        feedback add (M3, M4)."""
        with self.lock:
            issues = []
            for rec in self._docs(change):
                if rec["stage"] != stage:
                    continue
                st = self._status(change, rec)
                name = rec["title"] or rec["doc"]
                for k, v in st["sections"].items():
                    if v == "missing":
                        msg = f"{name}: {self._heading(rec, k)} hasn't been written yet."
                        issues.append({"doc": rec["doc"], "section": k, "code": "required_empty",
                                       "message": msg})
                    elif v == "open" and self.links(change, rec["doc"], k):
                        issues.append({"doc": rec["doc"], "section": k, "code": "open_question",
                                       "message": f"{name}: {self._heading(rec, k)} has an open question."})
                for i in st["issues"]:
                    if i["code"] != "required_empty":
                        issues.append({"doc": rec["doc"]} | i | {"message": f"{name}: {i['message']}"})
                if rec["kind"] == "json" and self.json_extra is not None:
                    for k, row in self._sections(change, rec["doc"]).items():
                        if row["content"].strip():
                            for m in self.json_extra(rec["doc"], json.loads(row["content"])):
                                issues.append({"doc": rec["doc"], "section": k,
                                               "code": "invalid", "message": f"{name}: {m}"})
            extra = extra or self.stage_extra
            if extra is not None:
                issues += extra(change, stage)
            return {"valid": not any(i["code"] == "schema_changed" for i in issues),
                    "complete": not issues, "issues": issues}

    # ======================================================================= writes
    def section_set(self, actor: Actor, change: str, doc: str, section: str, content: str,
                    if_hash: str | None, confirmed_by: str | None = None) -> dict:
        with self.lock:
            rec, row = self._prepare(actor, change, doc, section)
            current = row["hash"] if row else ""
            if (if_hash or "") != current:
                raise self._conflict(doc, section, row, change)
            return self._apply(actor, change, rec, section, content, row, "section_set",
                               confirmed_by=confirmed_by)

    def section_clear(self, actor: Actor, change: str, doc: str, section: str,
                      if_hash: str | None, confirmed_by: str | None = None) -> dict:
        with self.lock:
            rec, row = self._prepare(actor, change, doc, section)
            if (if_hash or "") != (row["hash"] if row else ""):
                raise self._conflict(doc, section, row, change)
            return self._apply(actor, change, rec, section, "", row, "section_cleared",
                               confirmed_by=confirmed_by)

    def section_edit(self, actor: Actor, change: str, doc: str, section: str,
                     edits: list[Mapping[str, Any]], confirmed_by: str | None = None) -> dict:
        """Exact find-and-replace, in order, all or none. Each ``find`` must match exactly once
        unless ``nth`` (1-based) picks one."""
        if not edits:
            raise DraftError("invalid", "Give at least one edit.")
        with self.lock:
            rec, row = self._prepare(actor, change, doc, section)
            text = row["content"] if row else ""
            done = []
            for e in edits:
                find, repl, nth = e.get("find"), e.get("replace"), e.get("nth")
                if not isinstance(find, str) or not find or not isinstance(repl, str):
                    raise DraftError("invalid", "Each edit needs a non-empty 'find' and a 'replace'.")
                count = text.count(find)
                data = self._current(doc, section, row, change) | {"find": find, "count": count}
                if count == 0:
                    raise DraftError("find_none", "That text isn't in the section (any more).", data)
                if nth is None and count > 1:
                    raise DraftError("find_ambiguous",
                                     f"That text appears {count} times; quote more or give nth.", data)
                n = 1 if nth is None else int(nth)
                if not 1 <= n <= count:
                    raise DraftError("find_ambiguous", f"nth must be between 1 and {count}.", data)
                at = -1
                for _ in range(n):
                    at = text.index(find, at + 1)
                text = text[:at] + repl + text[at + len(find):]
                done.append({"before": find, "after": repl})
            return self._apply(actor, change, rec, section, text, row, "section_edited",
                               edits=done, confirmed_by=confirmed_by)

    def notes_append(self, actor: Actor, change: str, text: str) -> dict:
        if not actor.is_agent:
            raise DraftError("agent_only", "The notes are the agent's.")
        if not text.strip():
            raise DraftError("invalid", "There is nothing to append.")
        with self.lock:
            rec, row = self._prepare(actor, change, NOTES, CONTENT)
            old = row["content"] if row else ""
            new = (old.rstrip("\n") + "\n\n" + text.strip("\n")) if old.strip() else text
            return self._apply(actor, change, rec, CONTENT, new, row, "section_edited",
                               edits=[{"before": "", "after": text}])

    def _prepare(self, actor: Actor, change: str, doc: str, key: str) -> tuple[dict, dict | None]:
        rec = self._doc(change, doc)
        self._check_write(actor, change, rec, key)
        self._key(rec, key)
        self._check_lock(actor, change, doc, key)
        return rec, self._sections(change, doc).get(key)

    def _current(self, doc: str, key: str, row: dict | None, change: str) -> dict:
        return {"doc": doc, "section": key, "current_content": row["content"] if row else "",
                "current_hash": row["hash"] if row else "", "rev": row["rev"] if row else 0,
                "last_actor": row["last_actor"] if row else None}

    def _conflict(self, doc: str, key: str, row: dict | None, change: str) -> DraftError:
        return DraftError("conflict", "Someone changed this section since you read it.",
                          self._current(doc, key, row, change))

    def _needs_confirmation(self, actor: Actor, change: str, doc: str, key: str,
                            confirmed_by: str | None, what: str) -> None:
        if confirmed_by and self.confirm(change, confirmed_by, doc, key):
            return
        raise DraftError("needs_user_confirmation",
                         f"{what} was written by the person: ask them first, then resend with "
                         "confirmed_by." + (f" {confirmed_by} isn't a settled yes linked to this "
                                            "section." if confirmed_by else ""),
                         {"doc": doc, "section": key})

    def _apply(self, actor: Actor, change: str, rec: dict, key: str, content: str,
               row: dict | None, kind: str, *, edits: list | None = None,
               confirmed_by: str | None = None) -> dict:
        """Ids, confirmation, validation, then commit one section write."""
        doc = rec["doc"]
        new = _canonical(content)
        authors = dict(row["item_authors"]) if row else {}
        retire: list[str] = []
        if rec["kind"] == "json":
            new = self._json_content(rec, new)
        elif rec["kind"] == "markdown":
            new, authors, retire = self._ids(actor, change, rec, key, new, row, confirmed_by)
        elif not self.schemas.get(rec["schema"]).fmt == "text":
            if errs := self.schemas.validate(rec["schema"], new):
                raise DraftError("invalid", "; ".join(errs), {"issues": errs})
        old = row["content"] if row else ""
        if new == old:
            return self._result(change, rec, {key: row["hash"] if row else ""}, self._rev(change))
        if (actor.is_agent and not new.strip() and row and row["last_actor"]["kind"] == "user"):
            self._needs_confirmation(actor, change, doc, key, confirmed_by,
                                     f"'{self._heading(rec, key)}'")
        if rec["kind"] == "markdown":
            rows = self._sections(change, doc)
            vals = self._values(change, rec, rows) | {key: new}
            self._validate(change, rec, vals, {key})
        tx = _Tx(self, change, actor)
        rev = tx.record(kind if new.strip() else "section_cleared", doc, key, before=old or None,
                        after=new or None, edits=edits)
        tx.sections[(doc, key)] = {"content": new, "hash": section_hash(new), "rev": rev,
                                   "last_actor": actor.to_dict(), "item_authors": authors}
        if retire:
            rec = rec | {"retired_ids": sorted(set(rec["retired_ids"]) | set(retire))}
        tx.docs[doc] = rec | {"updated_rev": rev}
        self._commit(tx)
        return self._result(change, tx.docs[doc], {key: section_hash(new)}, rev)

    def _validate(self, change: str, rec: dict, vals: Mapping[str, str], written: set[str],
                  blocks: list[dict] | None = None) -> None:
        rules = self.rules_of(rec)
        bl = blocks if blocks is not None else rec["blocks"]
        text = rules.render(rec["title"], vals, [(b["id"], b["title"]) for b in bl])
        bad = rules.validate(text, level=VALID, sections=written, resolver=self.resolver(change),
                             retired=[i for i in rec["retired_ids"]
                                      if i not in {b["id"] for b in bl}])
        if bad:
            raise DraftError("invalid", bad[0].message, {"issues": [i.to_dict() for i in bad]})

    def _json_content(self, rec: dict, content: str) -> str:
        if len(content) > MAX_JSON_CHARS:
            raise DraftError("too_large", "This document is too large.")
        try:
            data = json.loads(content) if content.strip() else None
        except json.JSONDecodeError as e:
            raise DraftError("invalid", f"Not valid JSON: {e.msg} (line {e.lineno}).") from None
        if data is None:
            return ""
        errs = self.schemas.validate_data(rec["schema"], data)
        if not errs and self.json_extra is not None:
            errs = self.json_extra(rec["doc"], data)
        if errs:
            raise DraftError("invalid", errs[0], {"issues": errs})
        return json.dumps(data, indent=2, ensure_ascii=False)

    def _ids(self, actor: Actor, change: str, rec: dict, key: str, new: str,
             row: dict | None, confirmed_by: str | None = None) -> tuple[str, dict, list[str]]:
        """Assign ids to new list items, refuse changed or invented ones, and work out what is
        removed (retired, and confirmed when the person wrote it)."""
        rules = self.rules_of(rec)
        part = rules.part(key)
        authors = dict(row["item_authors"]) if row else {}
        if part is None or part.fmt != "list" or "item_id" not in part.rule or not new.strip():
            if part is not None and part.fmt == "list" and "item_id" in part.rule and row:
                old_ids = list(authors)
                self._check_removal(actor, change, rec, key, old_ids, authors, confirmed_by)
                return new, {}, old_ids
            return new, authors, []
        items = rules.section_items(key, new)
        if items is None:                       # broken list: validation names the problem
            return new, authors, []
        prefix = part.rule["item_id"]
        rx = re.compile(rf"^\*\*({prefix}-([1-9][0-9]*))\*\*\s+(.*)$", re.S)
        old_items = rules.section_items(key, row["content"]) if row else []
        old = {m.group(1): m.group(3) for src in old_items or [] if (m := rx.match(src))}
        used = [int(i.split("-")[1]) for i in list(old) + [r for r in rec["retired_ids"]
                                                          if r.startswith(prefix + "-")]]
        used += [int(i.split("-")[1]) for i in self._docs_ids(change, rec, key, prefix)]
        nxt = max(used, default=0)
        out, new_authors, seen = [], {}, []
        for src in items:
            m = rx.match(src)
            if m is None:
                nxt += 1
                iid, text = f"{prefix}-{nxt}", src.strip()
                new_authors[iid] = actor.to_dict()
            else:
                iid, text = m.group(1), m.group(3).strip()
                if iid not in old:
                    if iid in rec["retired_ids"]:
                        raise DraftError("id_retired", f"{iid} was removed earlier; its id can't be "
                                                       "used again. Write new items without an id.",
                                         {"section": key, "id": iid})
                    raise DraftError("id_changed", f"{iid} isn't an item of this section: keep ids "
                                                   "as you read them, and write new items without one.",
                                     {"section": key, "id": iid})
                new_authors[iid] = (authors.get(iid) if old[iid].strip() == text
                                    else actor.to_dict()) or actor.to_dict()
            seen.append(iid)
            out.append(f"- **{iid}** " + " ".join(text.split("\n")))
        removed = [i for i in old if i not in seen]
        self._check_removal(actor, change, rec, key, removed, authors, confirmed_by)
        return "\n".join(out), new_authors, removed

    def _docs_ids(self, change: str, rec: dict, key: str, prefix: str) -> list[str]:
        """Ids of ``prefix`` elsewhere in the same document (other block fields)."""
        if "." not in key:
            return []
        field = key.split(".", 1)[1]
        out = []
        for k, r in self._sections(change, rec["doc"]).items():
            if k != key and k.endswith("." + field):
                out += [i for i in r["item_authors"] if i.startswith(prefix + "-")]
        return out

    def _check_removal(self, actor: Actor, change: str, rec: dict, key: str,
                       removed: list[str], authors: dict, confirmed_by: str | None) -> None:
        if not actor.is_agent:
            return
        theirs = [i for i in removed if (authors.get(i) or {}).get("kind") == "user"]
        if theirs:
            self._needs_confirmation(actor, change, rec["doc"], key, confirmed_by, ", ".join(theirs))

    def _result(self, change: str, rec: dict, hashes: dict, rev: int) -> dict:
        st = self._status(change, rec)
        return {"ok": True, "rev": rev, "hashes": hashes, "issues": st["issues"],
                "progress": {rec["doc"]: st["progress"]}}

    # ======================================================================= blocks
    def block_add(self, actor: Actor, change: str, doc: str, title: str,
                  fields: Mapping[str, str] | None = None) -> dict:
        with self.lock:
            rec = self._doc(change, doc)
            self._check_write(actor, change, rec, None)
            rules = self.rules_of(rec)
            if rules is None or not rules.repeat_id:
                raise DraftError("invalid", f"{doc} has no repeating blocks.")
            title = " ".join((title or "").split())
            if not title:
                raise DraftError("invalid", "A block needs a title.")
            used = [int(x.split("-")[1]) for x in [b["id"] for b in rec["blocks"]] + rec["retired_ids"]
                    if x.startswith(rules.repeat_id + "-")]
            bid = f"{rules.repeat_id}-{max(used, default=0) + 1}"
            fields = dict(fields or {})
            unknown = [k for k in fields if rules.part(f"{bid}.{k}") is None]
            if unknown:
                raise DraftError("unknown_section", f"Unknown parts: {', '.join(unknown)}.",
                                 {"fields": [f.key for f in rules.fields]})
            blocks = rec["blocks"] + [{"id": bid, "title": title, "author": actor.to_dict()}]
            rows = self._sections(change, doc)
            vals = self._values(change, rec, rows)
            new_rows = {}
            for k, v in fields.items():
                key = f"{bid}.{k}"
                content = _canonical(v)
                trial = rec | {"blocks": blocks}
                content, authors, _ = self._ids(actor, change, trial, key, content, None)
                vals[key] = content
                new_rows[key] = (content, authors)
            self._validate(change, rec, vals, set(new_rows), blocks=blocks)
            tx = _Tx(self, change, actor)
            rev = tx.record("block_added", doc, bid, after=title, detail={"block": bid})
            for key, (content, authors) in new_rows.items():
                if content.strip():
                    r = tx.record("section_set", doc, key, after=content)
                    tx.sections[(doc, key)] = {"content": content, "hash": section_hash(content),
                                               "rev": r, "last_actor": actor.to_dict(),
                                               "item_authors": authors}
            tx.docs[doc] = rec | {"blocks": blocks, "updated_rev": tx.rev}
            self._commit(tx)
            out = self._result(change, tx.docs[doc],
                               {k: section_hash(c) for k, (c, _) in new_rows.items()}, tx.rev)
            return out | {"id": bid, "rev_added": rev}

    def block_retire(self, actor: Actor, change: str, doc: str, block_id: str, reason: str,
                     confirmed_by: str | None = None) -> dict:
        with self.lock:
            rec = self._doc(change, doc)
            self._check_write(actor, change, rec, None)
            block = next((b for b in rec["blocks"] if b["id"] == block_id), None)
            if block is None:
                raise DraftError("unknown_section", f"{doc} has no {block_id}.",
                                 {"blocks": [b["id"] for b in rec["blocks"]]})
            rows = self._sections(change, doc)
            keys = [k for k in rows if k.startswith(block_id + ".")]
            for k in keys:
                self._check_lock(actor, change, doc, k)
            wrote = (block.get("author") or {}).get("kind") == "user" or any(
                rows[k]["last_actor"]["kind"] == "user" for k in keys)
            if actor.is_agent and wrote:
                self._needs_confirmation(actor, change, doc, block_id, confirmed_by, block_id)
            blocks = [b for b in rec["blocks"] if b["id"] != block_id]
            tx = _Tx(self, change, actor)
            rev = tx.record("block_retired", doc, block_id, before=block["title"],
                            detail={"block": block_id, "reason": reason, "sections": keys,
                                    "content": {k: rows[k]["content"] for k in keys},
                                    "author": block.get("author")})
            for k in keys:
                tx.sections[(doc, k)] = None
            tx.docs[doc] = rec | {"blocks": blocks, "updated_rev": rev,
                                  "retired_ids": sorted(set(rec["retired_ids"]) | {block_id})}
            self._commit(tx)
            return self._result(change, tx.docs[doc], {}, rev)

    def block_retitle(self, actor: Actor, change: str, doc: str, block_id: str, title: str) -> dict:
        with self.lock:
            rec = self._doc(change, doc)
            self._check_write(actor, change, rec, None)
            title = " ".join((title or "").split())
            if not title:
                raise DraftError("invalid", "A block needs a title.")
            blocks = [dict(b) for b in rec["blocks"]]
            block = next((b for b in blocks if b["id"] == block_id), None)
            if block is None:
                raise DraftError("unknown_section", f"{doc} has no {block_id}.")
            before, block["title"], block["author"] = block["title"], title, actor.to_dict()
            tx = _Tx(self, change, actor)
            rev = tx.record("block_retitled", doc, block_id, before=before, after=title)
            tx.docs[doc] = rec | {"blocks": blocks, "updated_rev": rev}
            self._commit(tx)
            return self._result(change, tx.docs[doc], {}, rev)

    def set_title(self, actor: Actor, change: str, doc: str, title: str) -> dict:
        with self.lock:
            rec = self._doc(change, doc)
            self._check_write(actor, change, rec, None)
            title = " ".join((title or "").split())
            if not title:
                raise DraftError("invalid", "A document needs a title.")
            tx = _Tx(self, change, actor)
            rev = tx.record("doc_retitled", doc, None, before=rec["title"], after=title)
            tx.docs[doc] = rec | {"title": title, "updated_rev": rev}
            self._commit(tx)
            return self._result(change, tx.docs[doc], {}, rev)

    # ===================================================================== comments
    def comment_start(self, actor: Actor, change: str, doc: str, section: str, text: str, *,
                      quote: str | None = None, prefix: str | None = None,
                      suffix: str | None = None) -> dict:
        if actor.is_agent:
            raise DraftError("user_only", "Only the person starts comment threads.")
        text = self._comment_text(text)
        with self.lock:
            rec = self._doc(change, doc)
            self._key(rec, section)
            n = len(self._q("SELECT 1 FROM draft_comments WHERE change=?", change)) + 1
            thread = f"c-{n}"
            th = {"thread": thread, "doc": doc, "section": section, "quote": quote,
                  "prefix": prefix, "suffix": suffix, "status": "open",
                  "messages": [{"actor": actor.to_dict(), "text": text,
                                "at": _now_iso(self.clock())}]}
            tx = _Tx(self, change, actor)
            rev = tx.record("comment_added", doc, section, after=text, detail={"thread": thread})
            tx.comments[thread] = th
            self._commit(tx)
            return {"ok": True, "rev": rev, "thread": th}

    def comment_reply(self, actor: Actor, change: str, thread: str, text: str,
                      resolve: bool = False) -> dict:
        text = self._comment_text(text)
        with self.lock:
            th = self._thread(change, thread)
            th["messages"].append({"actor": actor.to_dict(), "text": text,
                                   "at": _now_iso(self.clock())})
            tx = _Tx(self, change, actor)
            rev = tx.record("comment_replied", th["doc"], th["section"], after=text,
                            detail={"thread": thread})
            if resolve:
                th["status"] = "resolved"
                rev = tx.record("comment_resolved", th["doc"], th["section"], detail={"thread": thread})
            tx.comments[thread] = th
            self._commit(tx)
            return {"ok": True, "rev": rev, "thread": th}

    def comment_resolve(self, actor: Actor, change: str, thread: str, reopen: bool = False) -> dict:
        with self.lock:
            th = self._thread(change, thread)
            th["status"] = "open" if reopen else "resolved"
            tx = _Tx(self, change, actor)
            rev = tx.record("comment_reopened" if reopen else "comment_resolved", th["doc"],
                            th["section"], detail={"thread": thread})
            tx.comments[thread] = th
            self._commit(tx)
            return {"ok": True, "rev": rev, "thread": th}

    def comments_list(self, change: str, status: str | None = "open", doc: str | None = None) -> list[dict]:
        rows = [json.loads(r) for (r,) in self._q(
            "SELECT record FROM draft_comments WHERE change=? ORDER BY rowid", change)]
        return [t for t in rows if (status in (None, "all") or t["status"] == status)
                and (doc is None or t["doc"] == doc)]

    def _thread(self, change: str, thread: str) -> dict:
        row = self._q("SELECT record FROM draft_comments WHERE change=? AND thread=?", change, thread)
        if not row:
            raise DraftError("unknown_thread", f"There is no comment thread {thread}.")
        return json.loads(row[0][0])

    @staticmethod
    def _comment_text(text: str) -> str:
        text = (text or "").strip()
        if not text:
            raise DraftError("invalid", "A comment needs some text.")
        if len(text) > MAX_COMMENT_CHARS:
            raise DraftError("too_large", f"Comments are at most {MAX_COMMENT_CHARS} characters.")
        return text

    # ======================================================================= history
    def history(self, change: str, doc: str | None = None, section: str | None = None,
                turn: str | None = None, before_rev: int | None = None, limit: int = 200) -> list[dict]:
        sql, args = "SELECT record FROM draft_changes WHERE change=?", [change]
        if before_rev is not None:
            sql += " AND rev<?"
            args.append(before_rev)
        out = []
        for (r,) in self._q(sql + " ORDER BY rev DESC", *args):
            c = json.loads(r)
            if (doc and c["doc"] != doc) or (section and c["section"] != section) or (
                    turn and c["actor"].get("turn_id") != turn):
                continue
            out.append(c)
            if len(out) >= limit:
                break
        return out

    # ================================================== what the agent hasn't seen; activity
    def since(self, change: str, rev: int) -> dict:
        """Everything the person did after ``rev`` (10 § Telling the agent what changed): edits,
        comments, block and stage events – records whose actor isn't an agent."""
        edits, comments, other = [], [], []
        for (r,) in self._q("SELECT record FROM draft_changes WHERE change=? AND rev>? ORDER BY rev",
                            change, rev):
            c = json.loads(r)
            if c["actor"]["kind"] == "agent":
                continue
            item = {k: c[k] for k in ("rev", "doc", "section", "kind", "actor")}
            if c.get("undo_of"):
                item["undo_of"] = c["undo_of"]
            if c["kind"].startswith("comment_"):
                comments.append(item | {"thread": (c["detail"] or {}).get("thread"),
                                        "text": c["after"]})
            elif c["kind"].startswith(("section_", "block_", "doc_retitled")):
                edits.append(item)
            else:
                other.append(item | {"detail": c["detail"]})
        return {"edits": edits, "comments": comments, "events": other}

    def activity_post(self, actor: Actor, change: str, text: str, doc: str | None = None,
                      section: str | None = None) -> dict:
        """One plain-language line in the activity feed."""
        text = " ".join((text or "").split())
        if not text:
            raise DraftError("invalid", "An activity line needs some text.")
        if len(text) > 300:
            raise DraftError("too_large", "Keep activity lines under 300 characters.")
        with self.lock:
            if doc is not None:
                rec = self._doc(change, doc)
                if section is not None:
                    self._key(rec, section)
            tx = _Tx(self, change, actor)
            rev = tx.record("activity", doc, section, after=text)
            self._commit(tx)
            return {"ok": True, "rev": rev}

    def ref_options(self, change: str, doc: str, section: str) -> list[dict]:
        """The picker for an item_ref section or field: eligible ids with their text."""
        with self.lock:
            rec = self._doc(change, doc)
            self._key(rec, section)
            part = self.rules_of(rec).part(section) if rec["kind"] == "markdown" else None
            ref = part.rule.get("item_ref") if part else None
            if not ref:
                raise DraftError("invalid", f"{self._heading(rec, section)} isn't a reference list.")
            try:
                target = self._doc(change, ref["doc"])
            except DraftError:
                target = None
            if target is None or target["kind"] != "markdown" or "sections" not in ref:
                found = self.resolver(change).document(ref["doc"])
                ids = found.ids(ref.get("sections"), ref.get("ids")) if found else []
                return [{"id": i, "text": "", "doc": ref["doc"], "section": None} for i in ids]
            rules, rows = self.rules_of(target), self._sections(change, ref["doc"])
            out = []
            for key in ref["sections"]:
                items = rules.section_items(key, rows[key]["content"]) if key in rows else []
                for src in items or []:
                    m = re.match(r"^\*\*([A-Z][A-Z0-9]*-[0-9]+)\*\*\s+(.*)$", src, re.S)
                    if m:
                        out.append({"id": m.group(1), "text": " ".join(m.group(2).split()),
                                    "doc": ref["doc"], "section": key})
            return out

    def backlinks(self, change: str, doc: str) -> dict[str, list[dict]]:
        """What points at each item of ``doc`` (09 § Navigating the linked chain), computed, not
        stored: the reference lists citing it (a requirement's "From" citing an outcome) and,
        for a requirement, its delta spec. ``{id: [{doc, section, target, label}]}``."""
        with self.lock:
            self._doc(change, doc)
            out: dict[str, list[dict]] = {}
            for rec in self._docs(change):
                if doc == "requirements" and rec["doc"].startswith("specs/"):
                    out.setdefault(rec["doc"][6:], []).append(
                        {"doc": rec["doc"], "section": None, "target": None, "label": "Delta spec"})
                rules = self.rules_of(rec) if rec["kind"] == "markdown" else None
                if rules is None:
                    continue
                rows = self._sections(change, rec["doc"])
                for key, row in rows.items():
                    part = rules.part(key)
                    ref = part.rule.get("item_ref") if part else None
                    if not ref or ref.get("doc") != doc:
                        continue
                    block = key.split(".", 1)[0] if "." in key else None
                    label = block or f"{rec['title'] or rec['doc']} › {part.title}"
                    for src in rules.section_items(key, row["content"]) or []:
                        m = re.match(r"^([A-Z][A-Z0-9]*-[1-9][0-9]*)\b", src.strip())
                        if m:
                            out.setdefault(m.group(1), []).append(
                                {"doc": rec["doc"], "section": key, "target": block or key,
                                 "label": label})
            return out

    # ===================================================================== migration
    def migrate(self, change: str, stage: str) -> list[str]:
        """Move the stage's drafts to the current schema versions (06 § Schema versions):
        new sections appear empty, content of dropped sections moves to the notes, content
        now invalid stays and shows as ``schema_changed``. Returns the migrated documents."""
        done = []
        with self.lock:
            for rec in self._docs(change):
                if rec["stage"] != stage:
                    continue
                sch = self.schemas.get(rec["schema"])
                if sch.sha == rec["schema_sha"]:
                    continue
                tx = _Tx(self, change, Actor("system", "controller"))
                new = rec | {"schema_sha": sch.sha,
                             "rules": sch.body if sch.rules is not None else None}
                moved = []
                if sch.rules is not None:
                    keep = set(self.keys(new))
                    for k, row in self._sections(change, rec["doc"]).items():
                        if k not in keep:
                            moved.append((k, row["content"]))
                            tx.sections[(rec["doc"], k)] = None
                rev = tx.record("schema_migrated", rec["doc"], detail={
                    "from": rec["schema_sha"], "to": sch.sha, "moved": [k for k, _ in moved]})
                tx.docs[rec["doc"]] = new | {"updated_rev": rev}
                if moved:
                    nrow = self._sections(change, NOTES).get(CONTENT)
                    old = nrow["content"] if nrow else ""
                    add = "\n\n".join(f"Moved when the schema changed ({rec['doc']} › {k}):\n\n{c}"
                                      for k, c in moved)
                    text = (old.rstrip("\n") + "\n\n" + add) if old.strip() else add
                    r = tx.record("section_edited", NOTES, CONTENT, before=old or None, after=text)
                    tx.sections[(NOTES, CONTENT)] = {"content": text, "hash": section_hash(text),
                                                     "rev": r, "last_actor": tx.actor.to_dict(),
                                                     "item_authors": {}}
                self._commit(tx)
                done.append(rec["doc"])
        return done


class DraftResolver:
    """Cross-document rules over the drafts: the documents of stages being drafted, and the
    signed versions for accepted stages when a signed resolver is given (04 § Implementation)."""

    def __init__(self, store: DraftStore, change: str, signed: Resolver | None):
        self.store, self.change, self.signed = store, change, signed
        self._busy: set[str] = set()
        self._cache: dict[str, Resolved | None] = {}

    def document(self, doc: str) -> Resolved | None:
        if doc in self._cache:
            return self._cache[doc]
        try:
            rec = self.store._doc(self.change, doc)
        except DraftError:
            rec = None
        stage = self.store._stages(self.change).get(rec["stage"]) if rec and rec["stage"] else None
        if rec is None or (self.signed is not None and stage and stage["state"] == "accepted"):
            out = self.signed.document(doc) if self.signed is not None else None
        elif doc in self._busy:
            return None
        else:
            self._busy.add(doc)
            try:
                text = self.store.render(self.change, doc, rec=rec)
                sch = self.store.schemas.get(rec["schema"])
                out = resolved_from(text, sch.fmt, self.store.rules_of(rec), self)
            finally:
                self._busy.discard(doc)
        self._cache[doc] = out
        return out
