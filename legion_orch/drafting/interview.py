"""The Interview: questions the agent asks and the person answers
(docs/drafting-workspace/08-interview.md).

Questions are sections (``Q-n``) of the change's ``interview`` draft, holding JSON validated
against the ``interview`` schema's ``$defs/question`` plus the rules across questions (ids,
``depends_on``, answers that fit the kind). They change only through these operations, never
as plain section writes:

* the agent: ask (at most 5 a call), revise and withdraw an unanswered question, mark answers
  incorporated, link questions to sections;
* the person: answer, Agree, Agree with all remaining, Not sure, out of scope, change an answer.
  Each carries the question's ``hash`` as drawn, so nobody agrees to wording they didn't see.

A question linked to a section holds that section ``open`` until it is answered *and* the agent
has worked the answer in (``question_incorporated``). The stage's **play-back** – a ``confirm``
question with ``raised_by.ref = "playback"`` and no recommendation – must be answered yes before
Finalise, and goes stale when any section of the stage changes afterwards.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from jsonschema import Draft202012Validator

from .model import INTERVIEW, Actor, DraftError, section_hash
from .store import DraftStore, _now_iso, _Tx

MAX_PER_ROUND = 5
PLAYBACK = "playback"
QID = re.compile(r"^Q-([1-9][0-9]*)$")
OPEN, SETTLED, OUT, WITHDRAWN = "open", "settled", "out_of_scope", "withdrawn"
AGENT_FIELDS = ("stage", "title", "body", "kind", "options", "allow_other", "fields",
                "recommendation", "depends_on", "sections", "raised_by")
REVISABLE = ("title", "body", "kind", "options", "allow_other", "fields", "recommendation",
             "depends_on")
# section changes that make a play-back stale
SECTION_KINDS = ("section_set", "section_edited", "section_cleared", "block_added",
                 "block_retired", "block_retitled", "block_restored")


def _dumps(q: Mapping) -> str:
    return json.dumps(q, ensure_ascii=False, sort_keys=True)


class Interview:
    """The interview operations over a :class:`DraftStore`. Installs the store's hooks: open
    question links, ``confirmed_by`` checks, the stage's Finalise blockers and play-back
    staleness."""

    def __init__(self, store: DraftStore):
        self.store = store
        schema = store.schemas.get("interview").body
        self.validator = Draft202012Validator({"$ref": "#/$defs/question", "$defs": schema["$defs"]})
        store.links = self.open_links
        store.confirm = self.confirmed
        store.stage_extra = self.stage_issues
        store.on_change.append(self._stale_playbacks)

    # ====================================================================== reading
    def _ensure(self, tx: _Tx) -> dict:
        try:
            return self.store._doc(tx.change, INTERVIEW)
        except DraftError:
            rec = {"change": tx.change, "doc": INTERVIEW, "stage": None, "schema": "interview",
                   "schema_sha": self.store.schemas.get("interview").sha, "rules": None,
                   "kind": "interview", "title": "Interview", "blocks": [], "retired_ids": [],
                   "created_rev": tx.rev + 1, "updated_rev": tx.rev + 1, "deleted_rev": None}
            tx.docs[INTERVIEW] = rec
            tx.record("doc_created", INTERVIEW, detail={"schema": "interview"})
            return rec

    def questions(self, change: str) -> dict[str, dict]:
        rows = self.store._sections(change, INTERVIEW)
        out = {k: json.loads(r["content"]) | {"hash": r["hash"]} for k, r in rows.items()}
        return dict(sorted(out.items(), key=lambda kv: int(kv[0][2:])))

    def read(self, change: str, stage: str | None = None, status: str | None = None) -> dict:
        with self.store.lock:
            qs = [q for q in self.questions(change).values()
                  if (stage is None or q["stage"] == stage) and (status is None or q["status"] == status)]
            return {"questions": qs, "rev": self.store._rev(change)}

    def answered_since(self, change: str, rev: int) -> list[dict]:
        """The person's answers, Not sures and out-of-scopes after ``rev``, for the agent's
        wake summary: id, what happened, the value and whether it agreed."""
        out = []
        for c in self.store.history(change, doc=INTERVIEW, limit=10_000):
            if c["rev"] <= rev:
                break
            if c["actor"]["kind"] != "user":
                continue
            q = json.loads(c["after"])
            item = {"id": q["id"], "kind": c["kind"].removeprefix("question_")}
            if c["kind"] == "question_answered":
                item |= {"value": q["answer"]["value"],
                         "agreed_with_recommendation": q["answer"]["agreed_with_recommendation"],
                         "changed": bool((c["detail"] or {}).get("changed"))}
            elif q.get("note"):
                item["note"] = q["note"]
            out.append(item)
        return list(reversed(out))

    def _get(self, change: str, qid: str) -> dict:
        q = self.questions(change).get(qid)
        if q is None:
            raise DraftError("unknown_question", f"There is no question {qid}.", {"id": qid})
        return q

    # ======================================================================== hooks
    def open_links(self, change: str, doc: str, section: str) -> list[str]:
        """Questions holding a section open: linked and open, or answered but not worked in."""
        out = []
        for q in self.questions(change).values():
            for s in q.get("sections", []):
                if s["doc"] == doc and s["section"] == section and (
                        q["status"] == OPEN or (q["status"] == SETTLED and not s.get("incorporated"))):
                    out.append(q["id"])
        return out

    def confirmed(self, change: str, qid: str, doc: str, section: str) -> bool:
        """``confirmed_by``: a settled ``confirm`` question answered yes, linked to the section
        (or, for a block, to one of its fields)."""
        q = self.questions(change).get(qid)
        if q is None or q["status"] != SETTLED or q["kind"] != "confirm":
            return False
        if q["answer"]["value"].get("value") != "yes":
            return False
        return any(s["doc"] == doc and (s["section"] == section or s["section"].startswith(section + "."))
                   for s in q.get("sections", []))

    def stage_issues(self, change: str, stage: str) -> list[dict]:
        """What the interview adds to a stage's Finalise blockers (06)."""
        qs = [q for q in self.questions(change).values() if q["stage"] == stage]
        issues = []
        waiting = [q for q in qs if q["status"] == OPEN and q.get("raised_by", {}).get("ref") != PLAYBACK]
        if waiting:
            n = len(waiting)
            issues.append({"code": "open_question", "questions": [q["id"] for q in waiting],
                           "message": f"{n} question{'s' if n > 1 else ''} still open."})
        unworked = [q["id"] for q in qs if q["status"] == SETTLED
                    and any(not s.get("incorporated") for s in q.get("sections", []))]
        if unworked:
            issues.append({"code": "unincorporated", "questions": unworked,
                           "message": f"The agent hasn't worked in the answer to {', '.join(unworked)} yet."})
        pb = [q for q in qs if q.get("raised_by", {}).get("ref") == PLAYBACK]
        agreed = any(q["status"] == SETTLED and q["answer"]["value"].get("value") == "yes" for q in pb)
        if not agreed:
            issues.append({"code": "playback_missing",
                           "message": "The agent's summary of the stage hasn't been agreed yet."})
        return issues

    def _stale_playbacks(self, change: str, records: list[dict]) -> None:
        """Any section change in a stage withdraws its open play-back and invalidates an agreed
        one (08 § A play-back goes stale)."""
        touched = set()
        for r in records:
            if r["kind"] in SECTION_KINDS and r["doc"] not in (INTERVIEW, "notes"):
                try:
                    st = self.store._doc(change, r["doc"], deleted=True)["stage"]
                except DraftError:
                    continue
                if st:
                    touched.add(st)
        if not touched:
            return
        with self.store.lock:
            stale = [q for q in self.questions(change).values() if q["stage"] in touched
                     and q.get("raised_by", {}).get("ref") == PLAYBACK and q["status"] in (OPEN, SETTLED)]
            if not stale:
                return
            tx = _Tx(self.store, change, Actor("system", "drafting"))
            for q in stale:
                agreed = q["status"] == SETTLED
                new = self._strip(q) | {"status": WITHDRAWN, "note": (
                    "The documents changed after you agreed: the agent will check them with you again."
                    if agreed else "The documents changed: the agent will ask again.")}
                self._put(tx, new, "playback_invalidated", q)
            self.store._commit(tx)

    # =================================================================== validation
    @staticmethod
    def _strip(q: Mapping) -> dict:
        return {k: v for k, v in q.items() if k != "hash"}

    def _check(self, q: Mapping, known: Mapping[str, dict], change: str) -> None:
        errs = sorted(self.validator.iter_errors(q), key=lambda e: list(e.absolute_path))
        if errs:
            e = errs[0]
            where = "/".join(str(x) for x in e.absolute_path) or "question"
            raise DraftError("invalid", f"{q.get('id', 'The question')}: {where}: {e.message}",
                             {"issues": [{"path": where, "message": e.message} for e in errs[:8]]})
        for d in q.get("depends_on", []):
            if d not in known:
                raise DraftError("invalid", f"{q['id']} depends on {d}, which doesn't exist.")
        self._no_cycle(q, known)
        if "recommendation" in q:
            self._fits(q, q["recommendation"]["answer"], "The recommendation")
        if q.get("raised_by", {}).get("ref") == PLAYBACK:
            if q["kind"] != "confirm" or "recommendation" in q or q.get("sections"):
                raise DraftError("invalid", "The play-back is a confirm question with no "
                                            "recommendation, linked to no section.")
        for s in q.get("sections", []):
            rec = self.store._doc(change, s["doc"])
            if rec["doc"] == INTERVIEW:
                raise DraftError("invalid", "Questions link to document sections, not to the interview.")
            self.store._key(rec, s["section"])

    @staticmethod
    def _no_cycle(q: Mapping, known: Mapping[str, dict]) -> None:
        graph = {k: v.get("depends_on", []) for k, v in known.items()} | {q["id"]: q.get("depends_on", [])}
        seen, stack = set(), [q["id"]]
        while stack:
            n = stack.pop()
            for d in graph.get(n, []):
                if d == q["id"]:
                    raise DraftError("invalid", f"{q['id']} would depend on itself.")
                if d not in seen:
                    seen.add(d)
                    stack.append(d)

    @staticmethod
    def _fits(q: Mapping, value: Mapping, what: str = "The answer") -> None:
        """An answer value fits the question's kind and options (08 § Answer values)."""
        kind = q["kind"]
        opts = [o["value"] for o in q.get("options", [])]
        allowed = set(opts) | ({"other"} if q.get("allow_other") else set())

        def bad(msg: str):
            raise DraftError("invalid", f"{what} doesn't fit {q.get('id', 'the question')}: {msg}")
        if kind == "single_choice":
            v = value.get("value")
            if v not in allowed:
                bad("pick one of the options" + (" or 'other'" if q.get("allow_other") else ""))
            if (v == "other") != bool(value.get("other_text")):
                bad("'other' goes with other_text (and only then)")
        elif kind == "multi_choice":
            vs = value.get("values")
            if not isinstance(vs, list) or not vs or any(v not in allowed for v in vs):
                bad("pick one or more of the options")
            if ("other" in vs) != bool(value.get("other_text")):
                bad("'other' goes with other_text (and only then)")
        elif kind == "confirm":
            if value.get("value") not in ("yes", "no"):
                bad("the answer is yes or no")
        elif kind == "free_text":
            if not str(value.get("text") or "").strip():
                bad("write an answer")
        elif kind == "form":
            got = value.get("fields")
            if not isinstance(got, dict):
                bad("fill in the form")
            for f in q.get("fields", []):
                v = got.get(f["key"])
                if v in (None, "") and f.get("required"):
                    bad(f"{f['label']} is needed")
                if v not in (None, "") and f["kind"] == "number" and not isinstance(v, (int, float)):
                    bad(f"{f['label']} is a number")
                if v not in (None, "") and f["kind"] == "choice" and v not in [
                        o["value"] for o in f.get("options", [])]:
                    bad(f"{f['label']} is one of its options")
            if extra := set(got) - {f["key"] for f in q.get("fields", [])}:
                bad(f"unknown fields {sorted(extra)}")
        extra_keys = set(value) - {"value", "values", "text", "fields", "other_text", "note"}
        if extra_keys:
            bad(f"unknown keys {sorted(extra_keys)}")

    # ======================================================================= writing
    def _put(self, tx: _Tx, q: dict, kind: str, before: dict | None = None, **detail) -> int:
        content = _dumps(q)
        rev = tx.record(kind, INTERVIEW, q["id"], before=_dumps(before) if before else None,
                        after=content, detail={"question": q["id"], "stage": q["stage"]} | detail)
        tx.sections[(INTERVIEW, q["id"])] = {"content": content, "hash": section_hash(content),
                                            "rev": rev, "last_actor": tx.actor.to_dict(),
                                            "item_authors": {}}
        return rev

    def _agent_stage(self, actor: Actor, change: str) -> dict:
        if not actor.is_agent:
            raise DraftError("agent_only", "Only the agent asks questions.")
        st = next((s for s in self.store._stages(change).values() if s["ticket_id"] == actor.ticket), None)
        if st is None:
            raise DraftError("stale_ticket", "This ticket no longer drafts any stage of the change.")
        self.store._state_ok(st)
        return st

    def _user_stage_ok(self, change: str, q: Mapping) -> None:
        self.store._state_ok(self.store._stage(change, q["stage"]))

    def _hash_ok(self, q: Mapping, if_hash: str | None) -> None:
        if if_hash != q["hash"]:
            raise DraftError("conflict", f"{q['id']} changed since it was shown: here it is now.",
                             {"question": q})

    def ask(self, actor: Actor, change: str, questions: list[Mapping[str, Any]]) -> dict:
        if not questions:
            raise DraftError("invalid", "Ask at least one question.")
        if len(questions) > MAX_PER_ROUND:
            raise DraftError("too_many", f"At most {MAX_PER_ROUND} questions a round: ask the most "
                                         "important first; the rest wait for the next round.")
        with self.store.lock:
            st = self._agent_stage(actor, change)
            tx = _Tx(self.store, change, actor)
            self._ensure(tx)
            known = {k: self._strip(v) for k, v in self.questions(change).items()}
            n = max((int(k[2:]) for k in known), default=0)
            ids, now = [], _now_iso(self.store.clock())
            for raw in questions:
                if unknown := set(raw) - set(AGENT_FIELDS):
                    raise DraftError("invalid", f"Questions can't set {sorted(unknown)}.")
                n += 1
                q = {k: v for k, v in raw.items() if v is not None}
                q |= {"id": f"Q-{n}", "stage": q.get("stage") or st["stage"], "status": OPEN,
                      "asked_at": now, "raised_by": q.get("raised_by") or {"kind": actor.id}}
                q["sections"] = [{"doc": s["doc"], "section": s["section"], "incorporated": False}
                                 for s in q.get("sections", [])]
                if q["stage"] != st["stage"]:
                    raise DraftError("stage_readonly", f"You ask questions for the {st['stage']} stage.")
                if q.get("raised_by", {}).get("ref") == PLAYBACK and any(
                        v.get("stage") == st["stage"] and v.get("status") == OPEN
                        and v.get("raised_by", {}).get("ref") == PLAYBACK for v in known.values()):
                    raise DraftError("invalid", "There is already an open play-back for this stage.")
                self._check(q, known, change)
                known[q["id"]] = q
                self._put(tx, q, "question_asked")
                ids.append(q["id"])
            self.store._commit(tx)
            return {"ok": True, "ids": ids, "rev": tx.rev}

    def revise(self, actor: Actor, change: str, qid: str, changes: Mapping[str, Any]) -> dict:
        with self.store.lock:
            self._agent_stage(actor, change)
            q = self._get(change, qid)
            if q["status"] != OPEN:
                raise DraftError("question_settled", f"{qid} is {q['status'].replace('_', ' ')}; "
                                                     "only open questions can be revised.")
            if bad := set(changes) - set(REVISABLE):
                raise DraftError("invalid", f"Revisions can't change {sorted(bad)}.")
            before = self._strip(q)
            new = dict(before)
            for k, v in changes.items():
                if v is None:
                    new.pop(k, None)
                else:
                    new[k] = v
            new["not_sure"] = False
            known = {k: self._strip(v) for k, v in self.questions(change).items() if k != qid}
            self._check(new, known, change)
            tx = _Tx(self.store, change, actor)
            rev = self._put(tx, new, "question_revised", before)
            self.store._commit(tx)
            return {"ok": True, "rev": rev, "hash": section_hash(_dumps(new))}

    def withdraw(self, actor: Actor, change: str, qid: str, reason: str) -> dict:
        reason = " ".join((reason or "").split())
        if not reason:
            raise DraftError("invalid", "Say in a line why the question no longer matters.")
        with self.store.lock:
            self._agent_stage(actor, change)
            q = self._get(change, qid)
            if q["status"] != OPEN:
                raise DraftError("question_settled", f"{qid} isn't open.")
            tx = _Tx(self.store, change, actor)
            rev = self._put(tx, self._strip(q) | {"status": WITHDRAWN, "note": reason},
                            "question_withdrawn", self._strip(q))
            self.store._commit(tx)
            return {"ok": True, "rev": rev}

    def incorporated(self, actor: Actor, change: str, qid: str,
                     sections: Iterable[Mapping[str, str]]) -> dict:
        with self.store.lock:
            self._agent_stage(actor, change)
            q = self._get(change, qid)
            if q["status"] != SETTLED:
                raise DraftError("question_open", f"{qid} hasn't been answered yet.")
            want = {(s["doc"], s["section"]) for s in sections}
            have = {(s["doc"], s["section"]) for s in q.get("sections", [])}
            if missing := want - have:
                raise DraftError("invalid", f"{qid} isn't linked to "
                                            f"{', '.join(f'{d} › {k}' for d, k in sorted(missing))}.")
            new = self._strip(q)
            new["sections"] = [s | {"incorporated": s.get("incorporated", False)
                                    or (s["doc"], s["section"]) in want} for s in q["sections"]]
            tx = _Tx(self.store, change, actor)
            rev = self._put(tx, new, "question_incorporated", self._strip(q),
                            sections=[f"{d}.{k}" for d, k in sorted(want)])
            self.store._commit(tx)
            return {"ok": True, "rev": rev}

    def link(self, actor: Actor, change: str, qid: str, sections: Iterable[Mapping[str, str]],
             unlink: bool = False) -> dict:
        with self.store.lock:
            self._agent_stage(actor, change)
            q = self._get(change, qid)
            if q.get("raised_by", {}).get("ref") == PLAYBACK:
                raise DraftError("invalid", "The play-back is linked to no section.")
            pairs = [(s["doc"], s["section"]) for s in sections]
            cur = list(q.get("sections", []))
            if unlink:
                cur = [s for s in cur if (s["doc"], s["section"]) not in pairs]
            else:
                for d, k in pairs:
                    self.store._key(self.store._doc(change, d), k)
                    if all((s["doc"], s["section"]) != (d, k) for s in cur):
                        cur.append({"doc": d, "section": k, "incorporated": False})
            new = self._strip(q) | {"sections": cur}
            tx = _Tx(self.store, change, actor)
            rev = self._put(tx, new, "question_linked", self._strip(q))
            self.store._commit(tx)
            return {"ok": True, "rev": rev}

    # ===================================================================== the person
    def _settle(self, actor: Actor, change: str, q: dict, value: dict, agreed: bool) -> int:
        self._fits(q, value)
        now = _now_iso(self.store.clock())
        before = self._strip(q)
        new = dict(before)
        new.pop("note", None)
        new |= {"status": SETTLED, "not_sure": False, "settled_at": now,
                "answer": {"value": value, "agreed_with_recommendation": agreed,
                           "by": actor.ref(), "at": now}}
        # a changed answer must be worked in again
        new["sections"] = [s | {"incorporated": False} for s in q.get("sections", [])]
        tx = _Tx(self.store, change, actor)
        rev = self._put(tx, new, "question_answered", before,
                        agreed=agreed, changed=q["status"] == SETTLED)
        self.store._commit(tx)
        return rev

    def _user_q(self, actor: Actor, change: str, qid: str, if_hash: str | None) -> dict:
        if actor.is_agent:
            raise DraftError("user_only", "Only the person answers questions.")
        q = self._get(change, qid)
        self._user_stage_ok(change, q)
        self._hash_ok(q, if_hash)
        return q

    def answer(self, actor: Actor, change: str, qid: str, answer: Mapping[str, Any],
               if_hash: str | None) -> dict:
        """The person's own answer, or a changed one (Change answer reopens and re-settles)."""
        with self.store.lock:
            q = self._user_q(actor, change, qid, if_hash)
            if q["status"] not in (OPEN, SETTLED):
                raise DraftError("question_settled", f"{qid} is {q['status'].replace('_', ' ')}.")
            rev = self._settle(actor, change, q, dict(answer), agreed=False)
            return {"ok": True, "rev": rev}

    def agree(self, actor: Actor, change: str, qid: str, if_hash: str | None,
              note: str | None = None) -> dict:
        with self.store.lock:
            q = self._user_q(actor, change, qid, if_hash)
            if q["status"] != OPEN:
                raise DraftError("question_settled", f"{qid} isn't open.")
            if "recommendation" not in q:
                raise DraftError("no_recommendation", f"{qid} has no recommendation: answer it "
                                                      "in your own words.")
            value = dict(q["recommendation"]["answer"]) | ({"note": note} if note else {})
            rev = self._settle(actor, change, q, value, agreed=True)
            return {"ok": True, "rev": rev}

    def agree_all(self, actor: Actor, change: str, hashes: Mapping[str, str]) -> dict:
        """Agree with exactly the listed questions, as the confirmation showed them. All or
        none: any changed, answered, play-back or recommendation-less question refuses all."""
        if not hashes:
            raise DraftError("invalid", "List the questions to agree with.")
        with self.store.lock:
            qs = [self._user_q(actor, change, qid, h) for qid, h in hashes.items()]
            for q in qs:
                if q["status"] != OPEN or "recommendation" not in q or \
                        q.get("raised_by", {}).get("ref") == PLAYBACK:
                    raise DraftError("not_agreeable", f"{q['id']} can't be agreed in bulk: answer it "
                                                      "yourself.", {"id": q["id"]})
            rev = 0
            for q in qs:
                rev = self._settle(actor, change, q, dict(q["recommendation"]["answer"]), agreed=True)
            return {"ok": True, "rev": rev, "agreed": [q["id"] for q in qs]}

    def not_sure(self, actor: Actor, change: str, qid: str, if_hash: str | None,
                 note: str | None = None) -> dict:
        with self.store.lock:
            q = self._user_q(actor, change, qid, if_hash)
            if q["status"] != OPEN:
                raise DraftError("question_settled", f"{qid} isn't open.")
            new = self._strip(q) | {"not_sure": True} | ({"note": note} if note else {})
            tx = _Tx(self.store, change, actor)
            rev = self._put(tx, new, "question_not_sure", self._strip(q))
            self.store._commit(tx)
            return {"ok": True, "rev": rev}

    def out_of_scope(self, actor: Actor, change: str, qid: str, if_hash: str | None,
                     note: str | None = None) -> dict:
        with self.store.lock:
            q = self._user_q(actor, change, qid, if_hash)
            if q["status"] != OPEN:
                raise DraftError("question_settled", f"{qid} isn't open.")
            if q.get("sections"):
                raise DraftError("linked", f"{qid} is linked to a section, so it needs an answer.")
            if q.get("raised_by", {}).get("ref") == PLAYBACK:
                raise DraftError("invalid", "The play-back needs a yes or a no.")
            now = _now_iso(self.store.clock())
            new = self._strip(q) | {"status": OUT, "settled_at": now} | ({"note": note} if note else {})
            tx = _Tx(self.store, change, actor)
            rev = self._put(tx, new, "question_out_of_scope", self._strip(q))
            self.store._commit(tx)
            return {"ok": True, "rev": rev}


# ========================================================================== renderers
def _answer_text(q: Mapping) -> str:
    """An answer in plain words: option labels, text or fields, plus the note."""
    if q["status"] == OUT:
        return "out of scope" + (f" ({q['note']})" if q.get("note") else "")
    if q["status"] == WITHDRAWN:
        return "withdrawn" + (f": {q['note']}" if q.get("note") else "")
    v = q["answer"]["value"]
    labels = {o["value"]: o["label"] for o in q.get("options", [])}

    def label(x: str) -> str:
        return v.get("other_text", "") if x == "other" else labels.get(x, x)
    if "values" in v:
        out = ", ".join(label(x) for x in v["values"])
    elif "fields" in v:
        names = {f["key"]: f["label"] for f in q.get("fields", [])}
        out = "; ".join(f"{names.get(k, k)}: {x}" for k, x in v["fields"].items())
    elif "text" in v:
        out = v["text"]
    else:
        out = label(v.get("value", ""))
    if v.get("note"):
        out += f" ({v['note']})"
    if q["answer"].get("agreed_with_recommendation"):
        out += " (agreed with the recommendation)"
    return " ".join(out.split())


def render_questions_md(questions: Iterable[Mapping]) -> str:
    """``questions.md`` for Legion's G-I3: every question of the stage, all ticked."""
    lines = ["# Questions", ""]
    qs = [q for q in questions if q["status"] in (SETTLED, OUT, WITHDRAWN)]
    for q in qs:
        lines.append(f"- [x] {q['id']}: {q['title']} — {_answer_text(q)}")
    if not qs:
        lines.append("- [x] No questions were needed.")
    return "\n".join(lines) + "\n"


def render_decisions_md(stage: str, questions: Iterable[Mapping]) -> str:
    """``supporting/decisions.md``: the settled questions in plain words, oldest first."""
    qs = sorted((q for q in questions if q["status"] == SETTLED),
                key=lambda q: q.get("settled_at", ""))
    lines = [f"# Decisions — {stage}", ""]
    for q in qs:
        lines.append(f"- **{q['title']}** {_answer_text(q)} ({q['id']}, {q['settled_at'][:10]})")
    if not qs:
        lines.append("No decisions were recorded for this stage.")
    return "\n".join(lines) + "\n"


def render_interview_json(change: str, stage: str, all_questions: Mapping[str, Mapping]) -> str:
    """``supporting/interview.json``: the stage's questions, and under ``referenced`` the
    earlier-stage questions they depend on (05)."""
    clean = {k: {x: y for x, y in v.items() if x != "hash"} for k, v in all_questions.items()}
    mine = [q for q in clean.values() if q["stage"] == stage]
    ids = {q["id"] for q in mine}
    need, seen = [d for q in mine for d in q.get("depends_on", [])], set()
    while need:
        d = need.pop()
        if d in ids or d in seen or d not in clean:
            continue
        seen.add(d)
        need += clean[d].get("depends_on", [])
    out: dict[str, Any] = {"change_id": change, "questions": mine}
    if seen:
        out["referenced"] = [clean[d] for d in sorted(seen, key=lambda x: int(x[2:]))]
    return json.dumps(out, indent=2, ensure_ascii=False) + "\n"
