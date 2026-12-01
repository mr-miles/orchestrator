"""History, undo, restore, bookmarks and turn summaries (docs/drafting-workspace/10).

Everything here is a query over the change log (``draft_changes``) or a new write into it:

* **Undo** writes new records that reverse a change (``undo_of`` names it), so history stays
  linear. It applies only while what it reverses is still current – otherwise "This has
  changed since". **Undo turn** reverses every change of one agent turn in a single
  transaction, all or nothing; messages (activity lines, comment replies) stay.
* **Restore this version** sets a section back to its content at an earlier ``rev``, as a new
  edit by the person, validated like any other.
* **Bookmarks** say what each viewer has seen of each document: unread dots, and the changes
  highlighted since (a section-level marker and a word diff of the display text).
* **Summaries** phrase a group of records (a turn, an editing session) from their kinds, with no
  model involved: the turn summaries, History and the published ``supporting/activity.md``.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any

from .editor import inline_from_md
from .model import CONTENT, INTERVIEW, NOTES, Actor, DraftError, section_hash
from .store import DraftStore, _canonical, _Tx

SECTION = ("section_set", "section_edited", "section_cleared")
BLOCK = ("block_added", "block_retired", "block_retitled", "block_restored")
# what a document's history and highlights show (activity lines and comments have their panels)
DOC_KINDS = SECTION + BLOCK + ("doc_retitled",)
# kept when a turn is undone: what the agent said, not what it changed (and the interview
# document its first question created)
MESSAGES = ("activity", "comment_replied", "feedback_received", "doc_created")
STALE = "This has changed since. Open History to restore an older version."
REWRITTEN = 0.6                 # more than this changed: "Rewritten", not a word diff
SESSION_GAP_S = 600             # one person's edits this close together are one session
MAX_DIFF_TOKENS = 4000

_TOKEN = re.compile(r"\s+|\w+|[^\w\s]")
_ITEM = re.compile(r"^\*\*([A-Z][A-Z0-9]*-[1-9][0-9]*)\*\*\s+(.*)$", re.S)


def _stale(data: dict | None = None) -> DraftError:
    return DraftError("undo_stale", STALE, data or {})


# ============================================================================ display and diff
def display_text(md: str | None) -> str:
    """What the person sees of a section's source, as plain text: list markers become bullets,
    bold ids, emphasis, code and links lose their syntax, table rulers go."""
    out = []
    for line in (md or "").split("\n"):
        if re.fullmatch(r"\s*\|?(\s*:?-{3,}:?\s*\|?)+\s*", line):
            continue
        bullet = re.match(r"^\s*[-*]\s+", line)
        body = line[bullet.end():] if bullet else line
        text = "".join(n["text"] for n in inline_from_md(body)) if body.strip() else ""
        out.append(("• " if bullet else "") + text)
    return "\n".join(out).strip("\n")


def _weight(toks: Iterable[str]) -> int:
    return sum(len(t) for t in toks if not t.isspace())


def word_diff(before: str | None, after: str | None) -> dict:
    """A word diff of two versions' display text: ``diff`` is ``[[op, text]]`` with op ``eq``,
    ``del`` or ``ins`` (the ``eq`` and ``del`` parts spell the old text, ``eq`` and ``ins`` the
    new); ``rewritten`` when more than 60 % changed."""
    a, b = _TOKEN.findall(display_text(before)), _TOKEN.findall(display_text(after))
    if len(a) + len(b) > MAX_DIFF_TOKENS:
        ops = [("replace", 0, len(a), 0, len(b))] if a != b else [("equal", 0, len(a), 0, len(b))]
    else:
        ops = SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    # a run of spaces between two changes belongs to the change ("x y" → "p q", not x|p ␣ y|q)
    ops = [("replace" if t == "equal" and 0 < i < len(ops) - 1 and all(x.isspace() for x in a[i1:i2])
            else t, i1, i2, j1, j2) for i, (t, i1, i2, j1, j2) in enumerate(ops)]
    out: list[list[str]] = []
    dels: list[str] = []
    ins: list[str] = []
    same = 0

    def flush() -> None:
        for op, toks in (("del", dels), ("ins", ins)):
            if toks:
                out.append([op, "".join(toks)])
            toks.clear()
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            flush()
            same += _weight(a[i1:i2])
            if out and out[-1][0] == "eq":
                out[-1][1] += "".join(a[i1:i2])
            else:
                out.append(["eq", "".join(a[i1:i2])])
        else:
            dels += a[i1:i2]
            ins += b[j1:j2]
    flush()
    total = max(_weight(a), _weight(b))
    changed = 1 - same / total if total else 0.0
    return {"diff": out, "rewritten": bool(_weight(a)) and changed > REWRITTEN}


# ================================================================================= phrasing
def section_label(store: DraftStore, rec: Mapping | None, key: str | None) -> str:
    """"Outcomes", "REQ-2 Statement", the question id, or the document's title."""
    if rec is None or key is None:
        return (rec or {}).get("title") or ""
    if rec["doc"] == INTERVIEW:
        return key
    if rec["kind"] != "markdown" or key == CONTENT:
        return rec["title"] or rec["doc"]
    heading = store._heading(dict(rec), key)
    return f"{key.split('.', 1)[0]} {heading}" if "." in key else heading


def _who(actor: Mapping) -> str:
    if actor.get("kind") == "agent":
        return "Agent"
    if actor.get("kind") == "user":
        return actor.get("id") or "Someone"
    return "Legion"


class _Docs:
    """Document records by name (deleted ones too), cached for one query."""

    def __init__(self, store: DraftStore, change: str):
        self.store, self.change, self._c = store, change, {}

    def __call__(self, doc: str | None) -> dict | None:
        if doc is None:
            return None
        if doc not in self._c:
            try:
                self._c[doc] = self.store._doc(self.change, doc, deleted=True)
            except DraftError:
                self._c[doc] = None
        return self._c[doc]


def summarise(store: DraftStore, change: str, records: list[dict],
              targets: Mapping[str, dict] | None = None) -> dict:
    """A group of records (one turn, one editing session) in plain words, from their kinds:
    ``{headline, docs: [{doc, title, items}]}``. Several changes to one section read as one
    (first ``before`` → last ``after``). ``targets``: the records undone ones refer to."""
    docs = _Docs(store, change)
    targets = targets or {}
    added = {(r["doc"], r["section"]) for r in records if r["kind"] == "block_added"}
    sections: dict[tuple[str, str], list[dict]] = {}
    items: dict[str, list[str]] = {}
    asked = 0
    undos = 0

    def say(doc: str, text: str) -> None:
        lst = items.setdefault(doc, [])
        if text not in lst:
            lst.append(text)
    for r in records:
        k, doc, key = r["kind"], r["doc"], r["section"]
        if r.get("undo_of"):
            undos += 1
            t = targets.get(r["undo_of"])
            whose = ("the agent's" if t and t["actor"]["kind"] == "agent" else
                     "their own" if t and _who(t["actor"]) == _who(r["actor"]) else
                     f"{_who(t['actor'])}'s" if t else "a")
            label = section_label(store, docs(doc), key) if doc != INTERVIEW else key
            say(doc or "", f"undid {whose} change to {label}")
            continue
        if k in SECTION and doc:
            if key and "." in key and (doc, key.split(".", 1)[0]) in added:
                continue
            sections.setdefault((doc, key), []).append(r)
            say(doc, f"\0{key}")                # placeholder: keeps the order of first change
        elif k in BLOCK:
            verb = {"block_added": "added", "block_retired": "removed",
                    "block_retitled": "retitled", "block_restored": "restored"}[k]
            title = f': "{r["after"]}"' if k == "block_added" and r["after"] else ""
            say(doc, f"{key} {verb}{title}")
        elif k == "doc_retitled":
            say(doc, "title changed")
        elif doc == INTERVIEW and k.startswith("question_"):
            q = json.loads(r["after"] or "{}")
            if k == "question_asked":
                asked += 1
                continue
            phrase = {"question_answered": "answered", "question_incorporated": "answer worked in",
                      "question_revised": "revised", "question_withdrawn": "withdrawn",
                      "question_linked": "linked", "question_not_sure": "marked not sure",
                      "question_out_of_scope": "put out of scope",
                      "question_reopened": "reopened", "question_restored": "put back"}.get(k)
            if phrase is None:
                continue
            if k == "question_answered" and q.get("answer", {}).get("agreed_with_recommendation"):
                phrase += " (agreed with the recommendation)"
            say(INTERVIEW, f"{q.get('id') or key} {phrase}")
        elif k == "comment_replied":
            say(doc or "", "replied to a comment")
        elif k == "comment_added":
            say(doc or "", f"commented on {section_label(store, docs(doc), key)}")
        elif k == "comment_resolved":
            say(doc or "", "resolved a comment")
        elif k == "feedback_addressed":
            pts = (r["detail"] or {}).get("points") or []
            say("", f"feedback {', '.join(pts)} dealt with")
    if asked:
        items.setdefault(INTERVIEW, []).insert(0, f"{asked} new question{'s' if asked > 1 else ''}")
    out = []
    for doc, lst in items.items():
        phrases = []
        for p in lst:
            if p.startswith("\0"):
                key = p[1:]
                rs = sections[(doc, key)]
                before, after = rs[0]["before"], rs[-1]["after"]
                label = section_label(store, docs(doc), key)
                if not (before or "").strip():
                    p = f"{label} written"
                elif not (after or "").strip():
                    p = f"{label} cleared"
                elif word_diff(before, after)["rewritten"]:
                    p = f"{label} rewritten"
                else:
                    p = f"{label} edited"
            phrases.append(p)
        rec = docs(doc) if doc else None
        title = ("Interview" if doc == INTERVIEW else (rec or {}).get("title") or doc or "Workspace")
        out.append({"doc": doc or None, "title": title, "items": phrases})
    changed = len([d for d in out if d["doc"] not in (None, INTERVIEW, NOTES)])
    who = _who(records[0]["actor"]) if records else ""
    parts = []
    if changed:
        parts.append(f"changed {changed} document{'s' if changed > 1 else ''}")
    if asked:
        parts.append(f"asked {asked} question{'s' if asked > 1 else ''}")
    if undos:
        parts.append(f"undid {undos} change{'s' if undos > 1 else ''}")
    if not parts and out:
        parts.append("; ".join(out[0]["items"][:1]))
    return {"headline": f"{who} " + " · ".join(parts) if parts else "", "docs": out}


# ================================================================================ undo engine
class _Undo:
    """One undo's (or restore's) effects, checked against the current state as they're
    planned, applied in one transaction by :meth:`commit`."""

    def __init__(self, h: History, actor: Actor, change: str, *, locks: bool = True):
        self.h, self.s, self.actor, self.change, self.locks = h, h.store, actor, change, locks
        self.tx = _Tx(self.s, change, actor)
        self._rows: dict[str, dict[str, dict]] = {}
        self.written: dict[str, set[str]] = {}
        self._questions: dict[str, dict] | None = None
        self._feedback: dict[str, dict] = {}

    # ----------------------------------------------------------------------- state
    def rec(self, doc: str) -> dict:
        if doc not in self.tx.docs:
            try:
                self.tx.docs[doc] = self.s._doc(self.change, doc)
            except DraftError:
                raise _stale({"doc": doc}) from None
        return self.tx.docs[doc]

    def rows(self, doc: str) -> dict[str, dict]:
        if doc not in self._rows:
            self._rows[doc] = self.s._sections(self.change, doc)
        return self._rows[doc]

    def writable(self, stage: str | None) -> None:
        """Undo and restore follow the stage: only while it is being drafted (Reopen first)."""
        if stage is not None:
            self.s._state_ok(self.s._stage(self.change, stage))

    def _lock(self, doc: str, key: str) -> None:
        if self.locks:
            self.s._check_lock(self.actor, self.change, doc, key)

    def _authors(self, rec: dict, key: str, content: str, prev: Mapping) -> tuple[dict, set[str]]:
        """Item authors after the write, and the item ids the content holds."""
        rules = self.s.rules_of(rec) if rec["kind"] == "markdown" else None
        part = rules.part(key) if rules else None
        if part is None or part.fmt != "list" or "item_id" not in part.rule or not content.strip():
            return ({}, set()) if part is not None and part.fmt == "list" else (dict(prev), set())
        ids = [m.group(1) for src in rules.section_items(key, content) or []
               if (m := _ITEM.match(src))]
        return {i: prev.get(i) or self.actor.to_dict() for i in ids}, set(ids)

    # ------------------------------------------------------------------------- ops
    def section(self, doc: str, key: str, expect: str | None, to: str | None, *,
                undo_of: str | None, detail: dict | None = None) -> None:
        rec = self.rec(doc)
        self.writable(rec["stage"])
        try:
            self.s._key(rec, key)
        except DraftError:
            raise _stale({"doc": doc, "section": key}) from None
        self._lock(doc, key)
        rows = self.rows(doc)
        row = rows.get(key)
        cur = row["content"] if row else ""
        if expect is not None and cur != _canonical(expect):
            raise _stale(self.s._current(doc, key, row, self.change))
        new = _canonical(to or "")
        if new == cur:
            return
        authors, ids = self._authors(rec, key, new, row["item_authors"] if row else {})
        _, old_ids = self._authors(rec, key, cur, {})
        rec["retired_ids"] = sorted((set(rec["retired_ids"]) | (old_ids - ids)) - ids)
        rev = self.tx.record("section_set" if new.strip() else "section_cleared", doc, key,
                             before=cur or None, after=new or None, detail=detail, undo_of=undo_of)
        new_row = {"content": new, "hash": section_hash(new), "rev": rev,
                   "last_actor": self.actor.to_dict(), "item_authors": authors}
        rows[key] = new_row
        self.tx.sections[(doc, key)] = new_row
        rec["updated_rev"] = rev
        self.written.setdefault(doc, set()).add(key)

    def retire_block(self, doc: str, bid: str, *, undo_of: str | None) -> None:
        rec = self.rec(doc)
        self.writable(rec["stage"])
        block = next((b for b in rec["blocks"] if b["id"] == bid), None)
        if block is None:
            raise _stale({"doc": doc, "block": bid})
        rows = self.rows(doc)
        keys = sorted(k for k in rows if k.startswith(bid + "."))
        for k in keys:
            self._lock(doc, k)
        rev = self.tx.record("block_retired", doc, bid, before=block["title"], undo_of=undo_of,
                             detail={"block": bid, "reason": "undone", "sections": keys,
                                     "content": {k: rows[k]["content"] for k in keys}})
        for k in keys:
            del rows[k]
            self.tx.sections[(doc, k)] = None
        rec["blocks"] = [b for b in rec["blocks"] if b["id"] != bid]
        rec["retired_ids"] = sorted(set(rec["retired_ids"]) | {bid})
        rec["updated_rev"] = rev
        self.written.setdefault(doc, set())

    def restore_block(self, doc: str, bid: str, title: str, content: Mapping[str, str], *,
                      author: Mapping | None, undo_of: str | None) -> None:
        """The only way a retired block id comes back (10 § Undo)."""
        rec = self.rec(doc)
        self.writable(rec["stage"])
        if any(b["id"] == bid for b in rec["blocks"]):
            raise _stale({"doc": doc, "block": bid})
        blocks = rec["blocks"] + [{"id": bid, "title": title, "author": dict(author or
                                                                             self.actor.to_dict())}]
        rec["blocks"] = sorted(blocks, key=lambda b: int(b["id"].rsplit("-", 1)[1]))
        rec["retired_ids"] = sorted(set(rec["retired_ids"]) - {bid})
        rev = self.tx.record("block_restored", doc, bid, after=title, undo_of=undo_of,
                             detail={"block": bid, "sections": sorted(content),
                                     "content": dict(content)})
        rows = self.rows(doc)
        for k, text in content.items():
            if not (text or "").strip():
                continue
            authors, ids = self._authors(rec, k, text, {})
            rec["retired_ids"] = sorted(set(rec["retired_ids"]) - ids)
            row = {"content": text, "hash": section_hash(text), "rev": rev,
                   "last_actor": self.actor.to_dict(), "item_authors": authors}
            rows[k] = row
            self.tx.sections[(doc, k)] = row
        rec["updated_rev"] = rev
        self.written.setdefault(doc, set()).update(k for k, t in content.items() if t.strip())

    def block_title(self, doc: str, bid: str, expect: str, to: str, *, undo_of: str) -> None:
        rec = self.rec(doc)
        self.writable(rec["stage"])
        blocks = [dict(b) for b in rec["blocks"]]
        block = next((b for b in blocks if b["id"] == bid), None)
        if block is None or block["title"] != expect:
            raise _stale({"doc": doc, "block": bid})
        block["title"] = to
        rec["blocks"] = blocks
        rec["updated_rev"] = self.tx.record("block_retitled", doc, bid, before=expect, after=to,
                                            undo_of=undo_of)

    def doc_title(self, doc: str, expect: str, to: str, *, undo_of: str) -> None:
        rec = self.rec(doc)
        self.writable(rec["stage"])
        if rec["title"] != expect:
            raise _stale({"doc": doc})
        rec["title"] = to
        rec["updated_rev"] = self.tx.record("doc_retitled", doc, None, before=expect, after=to,
                                            undo_of=undo_of)

    def _question(self, qid: str) -> dict:
        iv = self.h.interview
        if iv is None:
            raise DraftError("not_undoable", "There is no interview here.")
        if self._questions is None:
            self._questions = iv.questions(self.change)
        q = self._questions.get(qid)
        if q is None:
            raise _stale({"question": qid})
        return q

    def question(self, qid: str, expect: str | None, new: dict | None, kind: str, *,
                 undo_of: str, need_open: bool = False) -> None:
        """Set a question back (``new``), or withdraw it (``new`` None); ``expect``: the
        question as the undone record left it."""
        iv = self.h.interview
        q = self._question(qid)
        cur = iv._strip(q)
        self.writable(q["stage"])
        if expect is not None and json.loads(expect) != cur:
            raise _stale({"question": qid})
        if need_open and q["status"] != "open":
            raise DraftError("undo_stale", f"{qid} has been answered since: it stays.", {"question": qid})
        if new is None:
            new = cur | {"status": "withdrawn", "note": "The person undid this question."}
        iv._put(self.tx, new, kind, cur)
        self.tx.records[-1]["undo_of"] = undo_of
        self._questions[qid] = new | {"hash": self.tx.sections[(INTERVIEW, qid)]["hash"]}

    def thread(self, thread: str, status: str, *, undo_of: str) -> None:
        th = self.s._thread(self.change, thread)
        rec = self.s._doc(self.change, th["doc"], deleted=True)
        self.writable(rec["stage"])
        if th["status"] == status:
            raise _stale({"thread": thread})
        th["status"] = status
        self.tx.record("comment_reopened" if status == "open" else "comment_resolved", th["doc"],
                       th["section"], detail={"thread": thread}, undo_of=undo_of)
        self.tx.comments[thread] = th

    def feedback_reopen(self, path: str, points: list[str], *, undo_of: str) -> None:
        if path not in self._feedback:
            row = self.s._q("SELECT record FROM draft_feedback WHERE change=? AND path=?",
                            self.change, path)
            if not row:
                raise _stale({"feedback": path})
            self._feedback[path] = json.loads(row[0][0])
        f = self._feedback[path]
        self.writable(f["stage"])
        for p in f["points"]:
            if p["id"] in points:
                if not p["addressed"]:
                    raise _stale({"feedback": path, "point": p["id"]})
                p |= {"addressed": False, "note": None}
        self.tx.record("feedback_reopened", None, undo_of=undo_of,
                       detail={"path": path, "points": sorted(points), "stage": f["stage"]})

    # ---------------------------------------------------------------------- commit
    def commit(self) -> dict:
        if not self.tx.records:
            return {"ok": True, "rev": self.s._rev(self.change), "records": [], "issues": [],
                    "progress": {}}
        for doc, keys in self.written.items():
            rec = self.tx.docs[doc]
            if rec["kind"] != "markdown":
                continue
            vals = self.s._values(self.change, rec, self.rows(doc))
            self.s._validate(self.change, rec, vals, keys, blocks=rec["blocks"])
        for path, f in self._feedback.items():
            self.s.conn.execute("INSERT OR REPLACE INTO draft_feedback VALUES (?,?,?)",
                                (self.change, path, json.dumps(f, ensure_ascii=False)))
        self.s._commit(self.tx)
        progress, issues = {}, []
        for doc in self.written:
            st = self.s._status(self.change, self.tx.docs[doc])
            progress[doc] = st["progress"]
            issues += [{"doc": doc} | i for i in st["issues"]]
        return {"ok": True, "rev": self.tx.rev, "records": [r["id"] for r in self.tx.records],
                "issues": issues, "progress": progress,
                "hashes": {f"{d}#{k}": r["hash"] for (d, k), r in self.tx.sections.items() if r}}


# ==================================================================================== History
class History:
    def __init__(self, store: DraftStore, interview: Any = None):
        self.store, self.interview = store, interview

    # ------------------------------------------------------------------------- reading
    def _records(self, change: str, after_rev: int = 0) -> list[dict]:
        return [json.loads(r) for (r,) in self.store._q(
            "SELECT record FROM draft_changes WHERE change=? AND rev>? ORDER BY rev", change, after_rev)]

    def record(self, change: str, change_id: str) -> dict:
        row = self.store._q("SELECT record FROM draft_changes WHERE change=? AND "
                            "json_extract(record, '$.id')=?", change, change_id)
        if not row:
            raise DraftError("unknown_change_record", f"There is no change {change_id}.")
        return json.loads(row[0][0])

    def _targets(self, change: str, records: Iterable[dict]) -> dict[str, dict]:
        ids = {r["undo_of"] for r in records if r.get("undo_of")}
        out = {}
        for i in ids:
            try:
                out[i] = self.record(change, i)
            except DraftError:
                pass
        return out

    @staticmethod
    def _before_of(r: dict, key: str) -> str | None:
        """The section's content just before record ``r``, if ``r`` touched it."""
        k, d = r["kind"], r["detail"] or {}
        if k in SECTION and r["section"] == key:
            return r["before"] or ""
        if k == "block_retired" and key in d.get("sections", ()):
            return d.get("content", {}).get(key, "")
        if k == "block_restored" and key in d.get("content", {}):
            return ""
        return None

    def content_at(self, change: str, doc: str, key: str, rev: int) -> str:
        """A section's content as it was at workspace ``rev``."""
        with self.store.lock:
            for r in self._records(change, rev):
                if r["doc"] == doc:
                    b = self._before_of(r, key)
                    if b is not None:
                        return b
            row = self.store._sections(change, doc).get(key)
            return row["content"] if row else ""

    def history(self, change: str, doc: str | None = None, section: str | None = None,
                before_rev: int | None = None, limit: int = 30) -> dict:
        """History, newest first, in groups: an agent turn, one person's editing session, or a
        stage event. Each group has its summary and its records, each record its word diff and
        whether it can be undone now; a turn whether it can be undone as a whole."""
        s = self.store
        with s.lock:
            recs = [r for r in reversed(self._records(change))
                    if (before_rev is None or r["rev"] < before_rev)
                    and r["kind"] != "activity"
                    and (doc is None or r["doc"] == doc)
                    and (section is None or r["section"] == section
                         or (r["section"] and section.startswith(r["section"] + ".")))]
            groups: list[dict] = []
            more = False
            for r in recs:
                g = groups[-1] if groups else None
                if g is not None and self._same_group(g["records"][-1], r):
                    g["records"].append(r)
                    continue
                if len(groups) >= limit:
                    more = True
                    break
                groups.append({"records": [r]})
            targets = self._targets(change, recs)
            docs = _Docs(s, change)
            out = []
            for g in groups:
                rs = list(reversed(g["records"]))
                a = rs[0]["actor"]
                kind = ("turn" if a["kind"] == "agent" and a.get("turn_id") else
                        "session" if a["kind"] == "user" else "event")
                item = {"kind": kind, "actor": a, "turn_id": a.get("turn_id"),
                        "from_rev": rs[0]["rev"], "to_rev": rs[-1]["rev"],
                        "started_at": rs[0]["at"], "ended_at": rs[-1]["at"],
                        "summary": summarise(s, change, rs, targets),
                        "records": [self._view(change, r, docs) for r in reversed(rs)]}
                if kind == "turn":
                    item["undo_turn"] = self._can(
                        change, lambda u, t=a["turn_id"]: self._plan_turn(u, change, t))
                out.append(item)
            return {"groups": out, "more": more,
                    "next_before_rev": out[-1]["from_rev"] if out and more else None}

    @staticmethod
    def _same_group(newer: dict, older: dict) -> bool:
        a, b = newer["actor"], older["actor"]
        if a["kind"] == "agent" and b["kind"] == "agent":
            return bool(a.get("turn_id")) and a.get("turn_id") == b.get("turn_id")
        if a["kind"] == "user" and b["kind"] == "user" and a["id"] == b["id"]:
            gap = (datetime.fromisoformat(newer["at"]) - datetime.fromisoformat(older["at"])).total_seconds()
            return gap <= SESSION_GAP_S
        return False

    def _view(self, change: str, r: dict, docs: _Docs) -> dict:
        out = dict(r)
        rec = docs(r["doc"])
        out["label"] = section_label(self.store, rec, r["section"]) if rec else r["section"]
        if r["kind"] in SECTION and r["doc"] != INTERVIEW:
            out |= word_diff(r["before"], r["after"])
        out["undo"] = self._can(change, lambda u: self._plan_change(u, change, r))
        return out

    def _can(self, change: str, plan) -> dict:
        """Whether an undo would apply now (planned, never committed; locks aside)."""
        try:
            plan(_Undo(self, Actor.user("history"), change, locks=False))
            return {"ok": True}
        except DraftError as e:
            return {"ok": False, "reason": e.message}

    # ----------------------------------------------------------------------- undo
    def _plan_change(self, u: _Undo, change: str, r: dict) -> None:
        k, doc, key, rid = r["kind"], r["doc"], r["section"], r["id"]
        d = r["detail"] or {}
        if k.startswith("stage_"):
            raise DraftError("not_undoable", "Stage changes can't be undone: Reopen the stage "
                                             "instead.")
        if k in SECTION and doc != INTERVIEW:
            u.section(doc, key, r["after"] or "", r["before"] or "", undo_of=rid)
        elif k in ("block_added", "block_restored"):
            later = [x for x in self._records(change, r["rev"])
                     if x["doc"] == doc and x["actor"].get("call_id") != r["actor"].get("call_id")
                     and x["section"] and (x["section"] == key or x["section"].startswith(key + "."))]
            if later:
                raise _stale({"doc": doc, "block": key})
            u.retire_block(doc, key, undo_of=rid)
        elif k == "block_retired":
            u.restore_block(doc, key, r["before"] or key, d.get("content") or {},
                            author=d.get("author"), undo_of=rid)
        elif k == "block_retitled":
            u.block_title(doc, key, r["after"], r["before"], undo_of=rid)
        elif k == "doc_retitled":
            u.doc_title(doc, r["after"], r["before"], undo_of=rid)
        elif doc == INTERVIEW and k == "question_asked":
            u.question(key, r["after"], None, "question_withdrawn", undo_of=rid, need_open=True)
        elif doc == INTERVIEW and k == "question_answered":
            q = u._question(key)
            if any(s.get("incorporated") for s in q.get("sections", [])):
                raise DraftError("undo_incorporated", f"The agent has already worked {key}'s answer "
                                                      "in: use Change answer instead.", {"question": key})
            cur = self.interview._strip(q)
            new = {k2: v for k2, v in cur.items() if k2 not in ("answer", "settled_at", "note")}
            new |= {"status": "open", "not_sure": False,
                    "sections": [s | {"incorporated": False} for s in cur.get("sections", [])]}
            u.question(key, r["after"], new, "question_reopened", undo_of=rid)
        elif doc == INTERVIEW and k in ("question_not_sure", "question_out_of_scope", "question_revised",
                                        "question_withdrawn", "question_incorporated", "question_linked",
                                        "question_reopened", "question_restored"):
            if not r["before"]:
                raise DraftError("not_undoable", "This can't be undone.")
            u.question(key, r["after"], json.loads(r["before"]),
                       "question_reopened" if r["actor"]["kind"] == "user" else "question_restored",
                       undo_of=rid)
        elif k in ("comment_resolved", "comment_reopened"):
            u.thread(d["thread"], "open" if k == "comment_resolved" else "resolved", undo_of=rid)
        elif k == "feedback_addressed":
            u.feedback_reopen(d["path"], list(d.get("points") or []), undo_of=rid)
        else:
            raise DraftError("not_undoable", "This can't be undone.")

    def _turn_records(self, change: str, turn_id: str) -> list[dict]:
        recs = [r for r in self._records(change)
                if r["actor"]["kind"] == "agent" and r["actor"].get("turn_id") == turn_id]
        if not recs:
            raise DraftError("unknown_turn", f"There is no agent turn {turn_id}.")
        return recs

    def _plan_turn(self, u: _Undo, change: str, turn_id: str) -> None:
        """Every change of one agent turn, reversed newest first (10 § Undo turn): per section,
        block, title or question, its state before the turn's first change, provided it's still
        as the turn's last change left it."""
        recs = self._turn_records(change, turn_id)
        calls = {r["actor"].get("call_id") for r in recs}
        added = {(r["doc"], r["section"]) for r in recs if r["kind"] == "block_added"}
        targets: dict[tuple, list[dict]] = {}
        for r in recs:
            k, doc, key = r["kind"], r["doc"], r["section"]
            if k in MESSAGES:
                continue
            if k in SECTION and doc != INTERVIEW:
                if key and "." in key and (doc, key.split(".", 1)[0]) in added:
                    continue                        # the block goes with its sections
                t = ("section", doc, key)
            elif k in BLOCK:
                t = ("block", doc, key)
            elif k == "doc_retitled":
                t = ("title", doc)
            elif doc == INTERVIEW and k.startswith("question_"):
                t = ("question", key)
            elif k in ("comment_resolved", "comment_reopened", "feedback_addressed"):
                t = ("one", r["id"])
            else:
                raise DraftError("not_undoable", f"This turn did something that can't be undone "
                                                 f"({k.replace('_', ' ')}).")
            targets.setdefault(t, []).append(r)
        for t, rs in sorted(targets.items(), key=lambda kv: -kv[1][-1]["rev"]):
            first, last = rs[0], rs[-1]
            if t[0] == "section":
                u.section(t[1], t[2], last["after"] or "", first["before"] or "", undo_of=last["id"],
                          detail={"turn": turn_id})
            elif t[0] == "block":
                doc, bid = t[1], t[2]
                kinds = [r["kind"] for r in rs]
                if (doc, bid) in added:
                    if "block_retired" in kinds:
                        continue                    # added and removed again: nothing to undo
                    later = [x for x in self._records(change, first["rev"])
                             if x["doc"] == doc and x["actor"].get("call_id") not in calls
                             and x["section"] and (x["section"] == bid
                                                   or x["section"].startswith(bid + "."))]
                    if later:
                        raise _stale({"doc": doc, "block": bid})
                    u.retire_block(doc, bid, undo_of=last["id"])
                elif "block_retired" in kinds:
                    retire = next(r for r in rs if r["kind"] == "block_retired")
                    title = first["before"] or bid
                    u.restore_block(doc, bid, title, (retire["detail"] or {}).get("content") or {},
                                    author=(retire["detail"] or {}).get("author"), undo_of=retire["id"])
                else:
                    u.block_title(doc, bid, last["after"], first["before"], undo_of=last["id"])
            elif t[0] == "title":
                u.doc_title(t[1], last["after"], first["before"], undo_of=last["id"])
            elif t[0] == "question":
                if first["kind"] == "question_asked":
                    u.question(t[1], last["after"], None, "question_withdrawn", undo_of=last["id"],
                               need_open=True)
                else:
                    u.question(t[1], last["after"], json.loads(first["before"]), "question_restored",
                               undo_of=last["id"])
            else:
                self._plan_change(u, change, first)

    def _user(self, actor: Actor) -> None:
        if actor.is_agent:
            raise DraftError("user_only", "Only the person undoes changes.")

    def undo_change(self, actor: Actor, change: str, change_id: str) -> dict:
        """Reverse one change, as a new change by the person (10 § Undo)."""
        self._user(actor)
        with self.store.lock:
            r = self.record(change, change_id)
            u = _Undo(self, actor, change)
            self._plan_change(u, change, r)
            return u.commit()

    def undo_turn(self, actor: Actor, change: str, turn_id: str) -> dict:
        """Reverse every change of one agent turn, all or nothing."""
        self._user(actor)
        with self.store.lock:
            u = _Undo(self, actor, change)
            self._plan_turn(u, change, turn_id)
            return u.commit()

    def restore(self, actor: Actor, change: str, doc: str, section: str, rev: int) -> dict:
        """Set a section to its content at ``rev``: a new edit by the person, validated against
        the schema the draft is pinned to now."""
        self._user(actor)
        with self.store.lock:
            rec = self.store._doc(change, doc)
            self.store._check_write(actor, change, rec, section)
            self.store._key(rec, section)
            if rev > self.store._rev(change):
                raise DraftError("invalid", "That version doesn't exist yet.")
            u = _Undo(self, actor, change)
            u.section(doc, section, None, self.content_at(change, doc, section, rev), undo_of=None,
                      detail={"restored_from": rev})
            return u.commit()

    # ------------------------------------------------------------------- bookmarks
    def seen(self, viewer: str, change: str, doc: str, rev: int) -> dict:
        """The viewer has seen ``doc`` as of ``rev`` (they left it, or clicked Done). A
        bookmark only moves forward."""
        s = self.store
        with s.lock:
            s._doc(change, doc)
            rev = min(rev, s._rev(change))
            s.conn.execute(
                "INSERT INTO draft_bookmarks VALUES (?,?,?,?) ON CONFLICT (change, viewer, doc) "
                "DO UPDATE SET seen_rev=max(seen_rev, excluded.seen_rev)", (change, viewer, doc, rev))
            s.conn.commit()
            return {"doc": doc, "seen_rev": self.bookmarks(viewer, change)[doc]}

    def bookmarks(self, viewer: str, change: str) -> dict[str, int]:
        return dict(self.store._q("SELECT doc, seen_rev FROM draft_bookmarks WHERE change=? AND "
                                  "viewer=?", change, viewer))

    def unread(self, viewer: str, change: str) -> list[str]:
        """Documents changed by someone else since the viewer last looked: the latest change
        after their bookmark wasn't theirs."""
        s = self.store
        with s.lock:
            marks = self.bookmarks(viewer, change)
            low = min([marks.get(d["doc"], 0) for d in s._docs(change)], default=0)
            latest: dict[str, dict] = {}
            for r in self._records(change, low):
                if r["doc"] and r["kind"] in DOC_KINDS and r["rev"] > marks.get(r["doc"], 0):
                    latest[r["doc"]] = r
            me = {"kind": "user", "id": viewer}
            return sorted(d for d, r in latest.items() if d not in (NOTES, INTERVIEW)
                          and {k: r["actor"].get(k) for k in ("kind", "id")} != me
                          and r["actor"]["kind"] != "system")

    def changes_since(self, viewer: str, change: str, doc: str, rev: int | None = None) -> dict:
        """What someone else changed in ``doc`` since the viewer's bookmark (or ``rev``), for
        the highlights: per section its word diff against the content then, who changed it and
        when; removed blocks, with whether they can be restored."""
        s = self.store
        with s.lock:
            rec = s._doc(change, doc)
            seen = rev if rev is not None else self.bookmarks(viewer, change).get(doc)
            current = s._rev(change)
            if seen is None:
                return {"doc": doc, "seen_rev": None, "rev": current, "sections": [], "removed": []}
            me = {"kind": "user", "id": viewer}
            recs = [r for r in self._records(change, seen) if r["doc"] == doc]
            others = [r for r in recs if {k: r["actor"].get(k) for k in ("kind", "id")} != me
                      and r["actor"]["kind"] != "system"]
            touched: dict[str, list[dict]] = {}
            for r in others:
                if r["kind"] in SECTION:
                    touched.setdefault(r["section"], []).append(r)
                elif r["kind"] in ("block_added", "block_restored"):
                    for k in s.keys(rec):
                        if k.startswith(r["section"] + "."):
                            touched.setdefault(k, []).append(r)
            rows = s._sections(change, doc)
            sections = []
            for k in s.keys(rec):
                if k not in touched:
                    continue
                before = self._at(recs, k, rows)
                now = rows[k]["content"] if k in rows else ""
                if before == now:
                    continue
                rs = touched[k]
                actors = list({json.dumps({"kind": r["actor"]["kind"], "id": r["actor"]["id"]},
                                          sort_keys=True): None for r in rs})
                sections.append({"key": k, "label": section_label(s, rec, k), "rev": rs[-1]["rev"],
                                 "at": rs[-1]["at"], "by": [json.loads(a) for a in actors],
                                 **word_diff(before, now)})
            live = {b["id"] for b in rec["blocks"]}
            removed = []
            for r in others:
                if r["kind"] == "block_retired" and r["section"] not in live:
                    removed.append({"block": r["section"], "title": r["before"], "change_id": r["id"],
                                    "by": {"kind": r["actor"]["kind"], "id": r["actor"]["id"]},
                                    "at": r["at"],
                                    "undo": self._can(
                                        change, lambda u, x=r: self._plan_change(u, change, x))})
            return {"doc": doc, "seen_rev": seen, "rev": current, "sections": sections,
                    "removed": removed}

    def _at(self, recs: list[dict], key: str, rows: Mapping[str, dict]) -> str:
        for r in recs:
            b = self._before_of(r, key)
            if b is not None:
                return b
        return rows[key]["content"] if key in rows else ""

    # -------------------------------------------------------------- turns, activity
    def turn_summary(self, change: str, turn_id: str) -> dict | None:
        with self.store.lock:
            try:
                recs = self._turn_records(change, turn_id)
            except DraftError:
                return None
            return summarise(self.store, change, [r for r in recs if r["kind"] != "activity"],
                             self._targets(change, recs))

    def activity_md(self, change: str, stage: str) -> str:
        """``supporting/activity.md``: the stage's records since its previous publish, in plain
        words (10 § Published activity summary). Agent turns as their summaries, the person's
        changes one line each."""
        s = self.store
        with s.lock:
            st = s._stage(change, stage)
            since = st.get("published_rev") or 0
            docs = {d["doc"] for d in s._docs(change) if d["stage"] == stage}
            every = self._records(change)
            published = [r for r in every if r["kind"] == "stage_awaiting_signoff"
                         and (r["detail"] or {}).get("stage") == stage]
            before = [r for r in published if (r["detail"] or {}).get("published_rev", r["rev"]) <= since]
            version = len(before) + 1
            name = stage.capitalize()
            lines = [f"# Activity — {name}, version {version}", ""]
            if before:
                prev = before[-1]
                back = next((r for r in every if r["rev"] > prev["rev"] and r["kind"].startswith("stage_")
                             and (r["detail"] or {}).get("stage") == stage
                             and (r["detail"] or {}).get("reason")), None)
                why = back["detail"]["reason"] if back else None
                when = _when(prev["at"])
                lines += [f"Since version {version - 1} (published {when}"
                          + (f', sent back: "{why}"' if why else "") + ").", ""]
            mine = [r for r in every if r["rev"] > since and r["kind"] != "activity"
                    and self._of_stage(r, stage, docs)]
            targets = self._targets(change, mine)
            groups: list[list[dict]] = []
            for r in mine:
                if r["actor"]["kind"] == "system" and not r["kind"].startswith("stage_publishing"):
                    continue
                if groups and self._same_group(r, groups[-1][-1]) and r["actor"]["kind"] == "agent":
                    groups[-1].append(r)
                else:
                    groups.append([r])
            counts: dict[str, int] = {}
            undos = 0
            day = None
            for g in groups:
                d = g[0]["at"][:10]
                if d != day:
                    day = d
                    lines += [f"## {_day(g[0]['at'])}", ""]
                who = _who(g[0]["actor"])
                t = g[0]["at"][11:16]
                if g[0]["kind"] == "stage_publishing":
                    lines.append(f"- {t} · finalised")
                    continue
                for r in g:
                    counts[who] = counts.get(who, 0) + 1
                    undos += bool(r.get("undo_of"))
                summ = summarise(s, change, g, targets)
                phrases = [(f"{x['title']}: " if x["doc"] not in docs | {INTERVIEW, None} else "") + p
                           for x in summ["docs"] for p in x["items"]]
                if not phrases:
                    continue
                if g[0]["actor"]["kind"] == "agent":
                    lines.append(f"- {t} · {who} · " + " · ".join(phrases))
                else:
                    lines += [f"- {t} · {who} · {p}" for p in phrases]
            if not counts:
                lines.append("No changes since the previous version.")
            else:
                parts = [f"{n} change{'s' if n > 1 else ''} by {'the agent' if w == 'Agent' else w}"
                         for w, n in counts.items()]
                if undos:
                    parts.append(f"{undos} undo{'s' if undos > 1 else ''}")
                lines += ["", "Totals: " + ", ".join(parts) + "."]
            return "\n".join(lines).rstrip("\n") + "\n"

    @staticmethod
    def _of_stage(r: dict, stage: str, docs: set[str]) -> bool:
        d = r["detail"] or {}
        if r["kind"].startswith("stage_"):
            return d.get("stage") == stage
        if r["doc"] == INTERVIEW:
            return d.get("stage") == stage
        if r["kind"].startswith("feedback_"):
            return d.get("stage") == stage
        return r["doc"] in docs


def _when(at: str) -> str:
    t = datetime.fromisoformat(at)
    return f"{t.day} {t.strftime('%b %Y %H:%M')}"


def _day(at: str) -> str:
    t = datetime.fromisoformat(at)
    return f"{t.day} {t.strftime('%b %Y')}"
