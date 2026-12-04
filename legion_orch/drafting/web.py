"""The browser's drafting API: ``/api/changes/{cid}/drafts/*`` (docs/drafting-workspace/11).

The same operations as the agent's tools, as the user: ``{kind: user, id: <approver>}``, with
the browser tab's ``client_id``. Reads are open, as for the rest of the operator API; writes go
through the operator app's checks (``api(write=True)``). Under Legion's trust model the
approver name is a record of who acted, not access control (spec 03 § 8).

Events (SSE) come in M5; interview, Finalise, Reopen and undo with their milestones.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from starlette.requests import Request
from starlette.routing import Route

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
          "stage_incomplete": 409, "delivery_started": 409, "unknown_feedback": 404}

BASE = "/api/changes/{cid}/drafts"


def user(body: dict) -> Actor:
    return Actor.user(str(body.get("approver") or ""), str(body.get("client_id") or "") or None)


def drafting_routes(store: DraftStore, api: Callable, interview: Interview | None = None,
                    on_wake: Callable[[str, str, str, str | None], None] | None = None,
                    finalise: Callable[[str, str], Awaitable[Any]] | None = None,
                    reopen: Callable[[str, str, str], Awaitable[Any]] | None = None,
                    feedback: Any = None) -> list[Route]:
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

    @api()
    async def refs(request: Request):
        return {"options": store.ref_options(cid(request), p(request, "doc"), p(request, "section"))}

    @api()
    async def comments(request: Request):
        q = request.query_params
        return {"threads": store.comments_list(cid(request), q.get("status", "open"), q.get("doc"))}

    @api()
    async def history(request: Request):
        q = request.query_params
        return {"changes": store.history(cid(request), q.get("doc"), q.get("section"), q.get("turn"),
                                         int_q(request, "before_rev"))}

    # ---------------------------------------------------------------------------- edit
    @api(write=True)
    async def lock(request: Request, body: dict):
        return store.lock_acquire(user(body), cid(request), p(request, "doc"), p(request, "section"))

    @api(write=True)
    async def unlock(request: Request, body: dict):
        return store.lock_release(user(body), cid(request), p(request, "doc"), p(request, "section"))

    @api(write=True)
    async def save(request: Request, body: dict):
        return store.section_set(user(body), cid(request), p(request, "doc"), p(request, "section"),
                                 str(body.get("content") or ""), body.get("if_hash"))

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
        Route(d + "/blocks", add_block, methods=["POST"]),
        Route(d + "/blocks/{block}", retire_block, methods=["DELETE"]),
        Route(d + "/blocks/{block}", retitle_block, methods=["PATCH"]),
        Route(d, read),
        Route(BASE + "/comments", comments, methods=["GET"]),
        Route(BASE + "/comments", comment, methods=["POST"]),
        Route(BASE + "/comments/{thread}/reply", reply, methods=["POST"]),
        Route(BASE + "/comments/{thread}/resolve", resolve, methods=["POST"]),
        Route(BASE + "/history", history),
        Route(BASE + "/stages/{stage}/mode", mode, methods=["POST"]),
        Route(BASE + "/stages/{stage}/finalise", finalise_stage, methods=["POST"]),
        Route(BASE + "/stages/{stage}/reopen", reopen_stage, methods=["POST"]),
        Route(BASE + "/feedback", feedback_list),
    ]
