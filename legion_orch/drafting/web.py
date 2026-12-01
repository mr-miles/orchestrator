"""The browser's drafting API: ``/api/changes/{cid}/drafts/*`` (docs/drafting-workspace/11).

The same operations as the agent's tools, as the user: ``{kind: user, id: <approver>}``, with
the browser tab's ``client_id``. Reads are open, as for the rest of the operator API; writes go
through the operator app's checks (``api(write=True)``). Under Legion's trust model the
approver name is a record of who acted, not access control (spec 03 § 8).

Events (SSE) come in M5; interview, Finalise, Reopen and undo with their milestones.
"""
from __future__ import annotations

from collections.abc import Callable

from starlette.requests import Request
from starlette.routing import Route

from .model import Actor, DraftError
from .store import DraftStore

STATUS = {"conflict": 409, "section_locked": 409, "find_none": 409, "find_ambiguous": 409,
          "unknown_change": 404, "unknown_stage": 404, "unknown_doc": 404,
          "unknown_section": 404, "unknown_thread": 404,
          "agent_only": 403, "user_only": 403, "use_question_tools": 403, "stale_ticket": 403,
          "stage_readonly": 409, "stage_publishing": 409, "stage_frozen": 409}

BASE = "/api/changes/{cid}/drafts"


def user(body: dict) -> Actor:
    return Actor.user(str(body.get("approver") or ""), str(body.get("client_id") or "") or None)


def drafting_routes(store: DraftStore, api: Callable) -> list[Route]:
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

    @api(write=True)
    async def comment(request: Request, body: dict):
        return store.comment_start(user(body), cid(request), str(body.get("doc") or ""),
                                   str(body.get("section") or ""), str(body.get("text") or ""),
                                   quote=body.get("quote"), prefix=body.get("prefix"),
                                   suffix=body.get("suffix"))

    @api(write=True)
    async def reply(request: Request, body: dict):
        return store.comment_reply(user(body), cid(request), p(request, "thread"),
                                   str(body.get("text") or ""))

    @api(write=True)
    async def resolve(request: Request, body: dict):
        return store.comment_resolve(user(body), cid(request), p(request, "thread"),
                                     reopen=bool(body.get("reopen")))

    @api(write=True)
    async def mode(request: Request, body: dict):
        return store.set_mode(user(body), cid(request), p(request, "stage"), str(body.get("mode") or ""))

    d = BASE + "/docs/{doc:path}"
    return [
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
    ]
