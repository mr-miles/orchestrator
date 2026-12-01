"""The browser's drafting API: ``/api/changes/{cid}/drafts/*`` (docs/drafting-workspace/11).

The same operations as the agent's tools, as the user: ``{kind: user, id: <approver>}``, with
the browser tab's ``client_id``. Reads are open, as for the rest of the operator API; writes go
through the operator app's checks (``api(write=True)``). Under Legion's trust model the
approver name is a record of who acted, not access control (spec 03 § 8).

Editors exchange structured values, never markdown: ``GET …/sections/{section}/editor`` gives the
section's value and rule, and a save may send ``editor`` instead of ``content`` (editor.py). Events
go on the change stream (events.py). History, undo, restore and bookmarks: history.py (10).
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from starlette.requests import Request
from starlette.routing import Route

from . import editor as ed
from .interview import Interview
from .model import Actor, DraftError
from .store import DraftStore

STATUS = {"conflict": 409, "section_locked": 409, "find_none": 409, "find_ambiguous": 409,
          "unknown_change": 404, "unknown_stage": 404, "unknown_doc": 404,
          "unknown_section": 404, "unknown_thread": 404,
          "agent_only": 403, "user_only": 403, "use_question_tools": 403, "stale_ticket": 403,
          "stage_readonly": 409, "stage_publishing": 409, "stage_frozen": 409,
          "unknown_question": 404, "question_settled": 409, "question_open": 409,
          "no_recommendation": 409, "not_agreeable": 409, "linked": 409,
          "stage_incomplete": 409, "delivery_started": 409, "unknown_feedback": 404,
          "not_editable": 403, "undo_stale": 409, "undo_incorporated": 409, "not_undoable": 409,
          "unknown_turn": 404, "unknown_change_record": 404}

BASE = "/api/changes/{cid}/drafts"


def user(body: dict) -> Actor:
    return Actor.user(str(body.get("approver") or ""), str(body.get("client_id") or "") or None)


def drafting_routes(store: DraftStore, api: Callable, interview: Interview | None = None,
                    on_wake: Callable[[str, str, str, str | None], None] | None = None,
                    finalise: Callable[[str, str], Awaitable[Any]] | None = None,
                    reopen: Callable[[str, str, str], Awaitable[Any]] | None = None,
                    feedback: Any = None, history: Any = None) -> list[Route]:
    """``on_wake(change, stage, trigger, detail)`` feeds the wake scheduler (08);
    ``finalise(change, stage)`` freezes a complete stage and starts its publish run (06)."""
    wake = on_wake or (lambda *a: None)
    def cid(request: Request) -> str:
        return request.path_params["cid"]

    def p(request: Request, name: str) -> str:
        return request.path_params[name]

    def int_q(request: Request, name: str) -> int | None:
        raw = request.query_params.get(name)
        if raw is None or raw == "":
            return None
        if not raw.isdigit():
            raise DraftError("invalid", f"{name} must be a non-negative integer")
        return int(raw)

    # ---------------------------------------------------------------------------- read
    @api()
    async def overview(request: Request):
        return store.overview(cid(request))

    @api()
    async def read(request: Request):
        sections = request.query_params.get("sections")
        return store.read(cid(request), p(request, "doc"),
                          sections.split(",") if sections else None, int_q(request, "since_rev"))

    @api()
    async def schema(request: Request):
        return store.schema(cid(request), p(request, "doc"))

    def part_of(change: str, doc: str, section: str):
        with store.lock:
            rec = store._doc(change, doc)
            store._key(rec, section)
            rules = store.rules_of(rec)
            part = rules.part(section) if rules is not None else None
            if part is None:
                raise DraftError("not_editable", "This part is written by the agent: comment to "
                                                 "ask for a change.")
            return rules, part

    @api()
    async def editor(request: Request):
        """A section's editor: its rule (format, limits, guidance), whether the person may edit
        it, and its content as the editor's value (09 § Editors)."""
        c, doc, key = cid(request), p(request, "doc"), p(request, "section")
        rules, part = part_of(c, doc, key)
        row = store.read(c, doc, [key])["sections"][0]
        body = row["content"]
        value = (ed.to_editor(part, body, rules.section_items(key, body) if part.fmt == "list"
                              else None) if ed.editable(part) else None)
        return {"doc": doc, "section": key, "hash": row["hash"], "rule": ed.describe(part),
                "value": value}

    @api()
    async def refs(request: Request):
        return {"options": store.ref_options(cid(request), p(request, "doc"), p(request, "section"))}

    @api()
    async def backlinks(request: Request):
        return {"backlinks": store.backlinks(cid(request), p(request, "doc"))}

    @api()
    async def comments(request: Request):
        q = request.query_params
        return {"threads": store.comments_list(cid(request), q.get("status", "open"), q.get("doc"))}

    @api()
    async def history_records(request: Request):
        q = request.query_params
        return {"changes": store.history(cid(request), q.get("doc"), q.get("section"), q.get("turn"),
                                         int_q(request, "before_rev"))}

    # ------------------------------------------------------------- history and undo (10)
    def viewer(request: Request) -> str:
        return request.query_params.get("viewer") or "operator"

    def hist():
        if history is None:
            raise DraftError("unavailable", "History isn't available here.")
        return history

    @api()
    async def history_groups(request: Request):
        q = request.query_params
        return hist().history(cid(request), q.get("doc"), q.get("section"),
                              int_q(request, "before_rev"))

    @api()
    async def turn_summary(request: Request):
        out = hist().turn_summary(cid(request), p(request, "turn"))
        if out is None:
            raise DraftError("unknown_turn", "There is no such agent turn.")
        return out

    @api()
    async def highlights(request: Request):
        return hist().changes_since(viewer(request), cid(request), p(request, "doc"),
                                    int_q(request, "rev"))

    @api()
    async def bookmarks(request: Request):
        h, c, v = hist(), cid(request), viewer(request)
        return {"bookmarks": h.bookmarks(v, c), "unread": h.unread(v, c)}

    @api(write=True)
    async def seen(request: Request, body: dict):
        rev = body.get("rev")
        if not isinstance(rev, int) or rev < 0:
            raise DraftError("invalid", "rev is the workspace revision you saw.")
        return hist().seen(user(body).id, cid(request), str(body.get("doc") or ""), rev)

    @api(write=True)
    async def undo_change(request: Request, body: dict):
        return hist().undo_change(user(body), cid(request), p(request, "id"))

    @api(write=True)
    async def undo_turn(request: Request, body: dict):
        return hist().undo_turn(user(body), cid(request), p(request, "turn"))

    @api(write=True)
    async def restore(request: Request, body: dict):
        rev = body.get("rev")
        if not isinstance(rev, int) or rev < 0:
            raise DraftError("invalid", "rev is the version to restore.")
        return hist().restore(user(body), cid(request), p(request, "doc"), p(request, "section"), rev)

    # ---------------------------------------------------------------------------- edit
    @api(write=True)
    async def lock(request: Request, body: dict):
        return store.lock_acquire(user(body), cid(request), p(request, "doc"), p(request, "section"))

    @api(write=True)
    async def unlock(request: Request, body: dict):
        return store.lock_release(user(body), cid(request), p(request, "doc"), p(request, "section"))

    @api(write=True)
    async def save(request: Request, body: dict):
        c, doc, key = cid(request), p(request, "doc"), p(request, "section")
        content = str(body.get("content") or "")
        if "editor" in body:                  # the editor's value, made canonical here (12)
            rules, part = part_of(c, doc, key)
            current = store.read(c, doc, [key])["sections"][0]["content"]
            items = rules.section_items(key, current) if part.fmt == "list" else None
            same = ed.editable(part) and ed.to_editor(part, current, items) == body["editor"]
            # unchanged in the editor: keep the text as written (wrapping, escapes), no write
            content = current if same else ed.from_editor(part, body["editor"])
        return store.section_set(user(body), c, doc, key, content, body.get("if_hash"),
                                 body.get("confirmed_by"))

    @api(write=True)
    async def add_block(request: Request, body: dict):
        return store.block_add(user(body), cid(request), p(request, "doc"), str(body.get("title") or ""),
                               body.get("fields") or {})

    @api(write=True)
    async def retire_block(request: Request, body: dict):
        return store.block_retire(user(body), cid(request), p(request, "doc"), p(request, "block"),
                                  str(body.get("reason") or ""))

    @api(write=True)
    async def retitle_block(request: Request, body: dict):
        return store.block_retitle(user(body), cid(request), p(request, "doc"), p(request, "block"),
                                   str(body.get("title") or ""))

    def stage_of_doc(change: str, doc: str) -> str | None:
        rec = store._doc(change, doc)
        if rec["stage"]:
            return rec["stage"]
        live = [s["stage"] for s in store.overview(change)["stages"] if s["state"] == "drafting"]
        return live[-1] if live else None

    @api(write=True)
    async def comment(request: Request, body: dict):
        out = store.comment_start(user(body), cid(request), str(body.get("doc") or ""),
                                  str(body.get("section") or ""), str(body.get("text") or ""),
                                  quote=body.get("quote"), prefix=body.get("prefix"),
                                  suffix=body.get("suffix"))
        if st := stage_of_doc(cid(request), out["thread"]["doc"]):
            wake(cid(request), st, "comment", out["thread"]["thread"])
        return out

    @api(write=True)
    async def reply(request: Request, body: dict):
        out = store.comment_reply(user(body), cid(request), p(request, "thread"),
                                  str(body.get("text") or ""))
        if st := stage_of_doc(cid(request), out["thread"]["doc"]):
            wake(cid(request), st, "comment", out["thread"]["thread"])
        return out

    @api(write=True)
    async def resolve(request: Request, body: dict):
        return store.comment_resolve(user(body), cid(request), p(request, "thread"),
                                     reopen=bool(body.get("reopen")))

    @api(write=True)
    async def mode(request: Request, body: dict):
        out = store.set_mode(user(body), cid(request), p(request, "stage"), str(body.get("mode") or ""))
        wake(cid(request), p(request, "stage"), "mode", out["mode"])
        return out

    # ----------------------------------------------------------------------- interview
    def q_stage(request: Request) -> str:
        return interview._get(cid(request), p(request, "qid"))["stage"]

    @api()
    async def interview_read(request: Request):
        q = request.query_params
        return interview.read(cid(request), q.get("stage"), q.get("status"))

    @api(write=True)
    async def answer(request: Request, body: dict):
        out = interview.answer(user(body), cid(request), p(request, "qid"), body.get("answer") or {},
                               body.get("if_hash"))
        wake(cid(request), q_stage(request), "answer", p(request, "qid"))
        return out

    @api(write=True)
    async def agree(request: Request, body: dict):
        out = interview.agree(user(body), cid(request), p(request, "qid"), body.get("if_hash"),
                              body.get("note"))
        wake(cid(request), q_stage(request), "agree", p(request, "qid"))
        return out

    @api(write=True)
    async def agree_all(request: Request, body: dict):
        hashes = body.get("questions") or {}
        if not isinstance(hashes, dict):
            raise DraftError("invalid", "questions is {question id: hash}")
        out = interview.agree_all(user(body), cid(request), hashes)
        for qid in out["agreed"]:
            wake(cid(request), interview._get(cid(request), qid)["stage"], "agree", qid)
        return out

    @api(write=True)
    async def not_sure(request: Request, body: dict):
        out = interview.not_sure(user(body), cid(request), p(request, "qid"), body.get("if_hash"),
                                 body.get("note"))
        wake(cid(request), q_stage(request), "not_sure", p(request, "qid"))
        return out

    @api(write=True)
    async def out_of_scope(request: Request, body: dict):
        out = interview.out_of_scope(user(body), cid(request), p(request, "qid"),
                                     body.get("if_hash"), body.get("note"))
        wake(cid(request), q_stage(request), "out_of_scope", p(request, "qid"))
        return out

    def drafting_stage(request: Request) -> str:
        st = [s["stage"] for s in store.overview(cid(request))["stages"] if s["state"] == "drafting"]
        if not st:
            raise DraftError("stage_readonly", "No stage is being drafted.")
        return st[-1]

    @api(write=True)
    async def done_for_now(request: Request, body: dict):
        wake(cid(request), drafting_stage(request), "done_for_now", None)
        return {"ok": True}

    @api(write=True)
    async def leave(request: Request, body: dict):
        wake(cid(request), drafting_stage(request), "leave", None)
        return {"ok": True}

    @api(write=True)
    async def finalise_stage(request: Request, body: dict):
        if finalise is None:
            raise DraftError("unavailable", "Finalise isn't available here.")
        out = await finalise(cid(request), p(request, "stage"))
        return out.model_dump(mode="json", exclude_none=True) if hasattr(out, "model_dump") else out

    @api(write=True)
    async def reopen_stage(request: Request, body: dict):
        if reopen is None:
            raise DraftError("unavailable", "Reopen isn't available here.")
        out = await reopen(cid(request), p(request, "stage"), str(body.get("reason") or ""))
        return out.model_dump(mode="json", exclude_none=True) if hasattr(out, "model_dump") else out

    @api()
    async def stage_check(request: Request):
        """What still blocks the stage's Finalise, in plain words (09 § Footer)."""
        return store.stage_check(cid(request), p(request, "stage"))

    @api()
    async def drafts_list(request: Request):
        """Every change with a drafting workspace, for Workloads → Drafts (09): its current
        stage, progress and what it waits on."""
        out = []
        for change in store.workspaces():
            ov = store.overview(change)
            stages = [s for s in ov["stages"] if s["state"] != "not_started"]
            if not stages:
                continue
            cur = next((s for s in stages if s["state"] in ("drafting", "publishing",
                                                             "awaiting_signoff")), stages[-1])
            open_q = (len(interview.read(change, cur["stage"], "open")["questions"])
                      if interview is not None else 0)
            fb = len(feedback.list(change, cur["stage"], "open")) if feedback is not None else 0
            if cur["state"] == "drafting":
                ready = store.stage_check(change, cur["stage"])["complete"]
                waiting = ("questions" if open_q else "finalise" if ready else "agent")
            else:
                waiting = cur["state"]
            unread = (len(history.unread(viewer(request), change))
                      if history is not None and "viewer" in request.query_params else 0)
            out.append({"change": change, "stage": cur["stage"], "state": cur["state"], "unread": unread,
                        "progress": cur["progress"], "open_questions": open_q,
                        "open_feedback": fb, "needs_review": cur["needs_review"],
                        "waiting": waiting, "rev": ov["rev"]})
        return {"drafts": out}

    @api()
    async def feedback_list(request: Request):
        if feedback is None:
            return {"feedback": []}
        q = request.query_params
        return {"feedback": feedback.list(cid(request), q.get("stage"), q.get("status", "open"))}

    d = BASE + "/docs/{doc:path}"
    interview_routes = [] if interview is None else [
        Route(BASE + "/interview", interview_read),
        Route(BASE + "/interview/agree-all", agree_all, methods=["POST"]),
        Route(BASE + "/interview/done-for-now", done_for_now, methods=["POST"]),
        Route(BASE + "/interview/leave", leave, methods=["POST"]),
        Route(BASE + "/interview/{qid}/answer", answer, methods=["POST"]),
        Route(BASE + "/interview/{qid}/agree", agree, methods=["POST"]),
        Route(BASE + "/interview/{qid}/not-sure", not_sure, methods=["POST"]),
        Route(BASE + "/interview/{qid}/out-of-scope", out_of_scope, methods=["POST"]),
    ]
    return interview_routes + [
        Route(BASE, overview),
        Route(d + "/schema", schema),
        Route(d + "/refs/{section}", refs),
        Route(d + "/sections/{section}/lock", lock, methods=["POST"]),
        Route(d + "/sections/{section}/lock", unlock, methods=["DELETE"]),
        Route(d + "/sections/{section}", save, methods=["PUT"]),
        Route(d + "/sections/{section}/editor", editor),
        Route(d + "/sections/{section}/restore", restore, methods=["POST"]),
        Route(d + "/highlights", highlights),
        Route(d + "/backlinks", backlinks),
        Route(d + "/blocks", add_block, methods=["POST"]),
        Route(d + "/blocks/{block}", retire_block, methods=["DELETE"]),
        Route(d + "/blocks/{block}", retitle_block, methods=["PATCH"]),
        Route(d, read),
        Route(BASE + "/comments", comments, methods=["GET"]),
        Route(BASE + "/comments", comment, methods=["POST"]),
        Route(BASE + "/comments/{thread}/reply", reply, methods=["POST"]),
        Route(BASE + "/comments/{thread}/resolve", resolve, methods=["POST"]),
        Route(BASE + "/history", history_records),
        Route(BASE + "/history/groups", history_groups),
        Route(BASE + "/turns/{turn}/summary", turn_summary),
        Route(BASE + "/undo/change/{id}", undo_change, methods=["POST"]),
        Route(BASE + "/undo/turn/{turn}", undo_turn, methods=["POST"]),
        Route(BASE + "/seen", bookmarks, methods=["GET"]),
        Route(BASE + "/seen", seen, methods=["POST"]),
        Route(BASE + "/stages/{stage}/mode", mode, methods=["POST"]),
        Route(BASE + "/stages/{stage}/finalise", finalise_stage, methods=["POST"]),
        Route(BASE + "/stages/{stage}/reopen", reopen_stage, methods=["POST"]),
        Route(BASE + "/feedback", feedback_list),
        Route(BASE + "/stages/{stage}/check", stage_check),
        Route("/api/drafts", drafts_list),
    ]
