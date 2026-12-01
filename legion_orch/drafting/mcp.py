"""The drafting tools on ``/drafting/mcp`` (docs/drafting-workspace/07).

Served on the agent listener next to ``/mcp``, to drafting roles only (explorer, intake,
planner), with the same gateway-injected, ticket-scoped bearer: the caller is the live run
behind it. The store then checks that the run's ticket is the current ticket of the stage it
writes to (``stale_ticket``, ``stage_readonly``).

Refusals are returned, not raised: ``{"ok": false, "error": {code, message, data}}``, so the
agent sees the code and the data it needs to recover (current content, hash, holder…). Only a
caller that isn't a drafting run gets a :class:`ToolError`.

This milestone serves the document, section, notes, comment and activity tools; the interview
(M3), feedback and publish tools (M4) are added with their milestones.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .descriptions import DESCRIPTIONS
from .interview import Interview
from .model import DRAFTING_ROLES, Actor, DraftError
from .publish import publish_render
from .store import DraftStore

INSTRUCTIONS = """Drafting tools: you and one person write this stage's documents together.
Load the drafting-protocol skill first. Call draft_overview() at the start of every turn.
Everything the person sees from you goes through these tools; your text output is never shown.
Refusals come back as {"ok": false, "error": {"code", "message", "data"}}: read the code and
data, fix, resend."""

DOC_TOOLS = ("draft_overview", "draft_read", "draft_schema", "comments_list", "section_set",
             "section_edit", "section_clear", "block_add", "block_retire", "block_retitle",
             "focus", "notes_append", "comment_reply", "activity_post", "stage_check")
INTERVIEW_TOOLS = ("interview_read", "questions_ask", "question_revise", "question_withdraw",
                   "question_incorporated", "question_link")
PUBLISH_TOOLS = ("publish_render",)
FEEDBACK_TOOLS = ("feedback_list", "feedback_raise", "feedback_addressed")
SERVED = DOC_TOOLS + INTERVIEW_TOOLS + PUBLISH_TOOLS + FEEDBACK_TOOLS
# The gateway's allowlist for /drafting/mcp (${DRAFTING_TOOLS}) is generated from this list.
DRAFTING_TOOLS = SERVED

# (change id, ticket, role, run id) behind a request, or None
Caller = Callable[[Any], tuple[str, str, str, str] | None]


def build_drafting_mcp(store: DraftStore, caller: Caller, middleware: list | None = None,
                       interview: Interview | None = None, feedback: Any = None) -> MCPServer:
    server = MCPServer("drafting", instructions=INSTRUCTIONS, middleware=middleware or [])

    def who(ctx: Context) -> tuple[str, Actor]:
        found = caller(ctx.request_context.request)
        if found is None:
            raise ToolError("no live run for this sandbox identity")
        change, ticket, role, run_id = found
        if role not in DRAFTING_ROLES:
            raise ToolError(f"the drafting tools are for drafting roles ({', '.join(DRAFTING_ROLES)})")
        return change, Actor.agent(role, ticket, turn_id=run_id)

    def call(ctx: Context, fn: Callable[[str, Actor], dict | list]) -> Any:
        change, actor = who(ctx)
        try:
            return fn(change, actor)
        except DraftError as e:
            return e.to_dict()

    def tool(name: str):
        return server.tool(name=name, description=DESCRIPTIONS[name])

    def stage_of(change: str, actor: Actor) -> dict | None:
        return next((s for s in store._stages(change).values() if s["ticket_id"] == actor.ticket), None)

    # ------------------------------------------------------------------------- read
    @tool("draft_overview")
    async def draft_overview(ctx: Context) -> dict:
        def run(change, actor):
            out = store.overview(change)
            st = stage_of(change, actor)
            out["since_last_turn"] = store.since(change, st["agent_seen_rev"] if st else 0)
            if st:
                out["your_stage"] = st["stage"]
            if interview is not None:
                qs = interview.questions(change).values()
                out["open_questions"] = sum(q["status"] == "open" for q in qs)
                out["since_last_turn"]["answers"] = interview.answered_since(
                    change, st["agent_seen_rev"] if st else 0)
            return out
        return call(ctx, run)

    @tool("draft_read")
    async def draft_read(ctx: Context, doc: str, sections: list[str] | None = None,
                         since_rev: int | None = None) -> dict:
        return call(ctx, lambda change, _: store.read(change, doc, sections, since_rev))

    @tool("draft_schema")
    async def draft_schema(ctx: Context, doc: str) -> dict:
        return call(ctx, lambda change, _: store.schema(change, doc))

    @tool("comments_list")
    async def comments_list(ctx: Context, status: str | None = "open", doc: str | None = None) -> dict:
        return call(ctx, lambda change, _: {"threads": store.comments_list(change, status, doc)})

    # ------------------------------------------------------------------------ write
    @tool("section_set")
    async def section_set(ctx: Context, doc: str, section: str, content: str,
                          if_hash: str | None = None, confirmed_by: str | None = None) -> dict:
        return call(ctx, lambda change, a: store.section_set(a, change, doc, section, content,
                                                             if_hash, confirmed_by))

    @tool("section_edit")
    async def section_edit(ctx: Context, doc: str, section: str, edits: list[dict[str, Any]],
                           confirmed_by: str | None = None) -> dict:
        return call(ctx, lambda change, a: store.section_edit(a, change, doc, section, edits,
                                                              confirmed_by))

    @tool("section_clear")
    async def section_clear(ctx: Context, doc: str, section: str, if_hash: str | None = None,
                            confirmed_by: str | None = None) -> dict:
        return call(ctx, lambda change, a: store.section_clear(a, change, doc, section, if_hash,
                                                               confirmed_by))

    @tool("block_add")
    async def block_add(ctx: Context, doc: str, title: str,
                        fields: dict[str, str] | None = None) -> dict:
        return call(ctx, lambda change, a: store.block_add(a, change, doc, title, fields))

    @tool("block_retire")
    async def block_retire(ctx: Context, doc: str, block_id: str, reason: str,
                           confirmed_by: str | None = None) -> dict:
        return call(ctx, lambda change, a: store.block_retire(a, change, doc, block_id, reason,
                                                              confirmed_by))

    @tool("block_retitle")
    async def block_retitle(ctx: Context, doc: str, block_id: str, title: str) -> dict:
        return call(ctx, lambda change, a: store.block_retitle(a, change, doc, block_id, title))

    @tool("focus")
    async def focus(ctx: Context, doc: str, section: str) -> dict:
        return call(ctx, lambda change, a: store.focus(a, change, doc, section))

    @tool("notes_append")
    async def notes_append(ctx: Context, text: str) -> dict:
        return call(ctx, lambda change, a: store.notes_append(a, change, text))

    @tool("comment_reply")
    async def comment_reply(ctx: Context, thread: str, text: str, resolve: bool = False) -> dict:
        return call(ctx, lambda change, a: store.comment_reply(a, change, thread, text, resolve))

    @tool("activity_post")
    async def activity_post(ctx: Context, text: str, doc: str | None = None,
                            section: str | None = None) -> dict:
        return call(ctx, lambda change, a: store.activity_post(a, change, text, doc, section))

    @tool("stage_check")
    async def stage_check(ctx: Context, stage: str) -> dict:
        return call(ctx, lambda change, _: store.stage_check(change, stage))

    if interview is None:
        return server

    # -------------------------------------------------------------------- interview
    @tool("interview_read")
    async def interview_read(ctx: Context, stage: str | None = None, status: str | None = None) -> dict:
        return call(ctx, lambda change, _: interview.read(change, stage, status))

    @tool("questions_ask")
    async def questions_ask(ctx: Context, questions: list[dict[str, Any]]) -> dict:
        return call(ctx, lambda change, a: interview.ask(a, change, questions))

    @tool("question_revise")
    async def question_revise(ctx: Context, id: str, changes: dict[str, Any]) -> dict:
        return call(ctx, lambda change, a: interview.revise(a, change, id, changes))

    @tool("question_withdraw")
    async def question_withdraw(ctx: Context, id: str, reason: str) -> dict:
        return call(ctx, lambda change, a: interview.withdraw(a, change, id, reason))

    @tool("question_incorporated")
    async def question_incorporated(ctx: Context, id: str, sections: list[dict[str, str]]) -> dict:
        return call(ctx, lambda change, a: interview.incorporated(a, change, id, sections))

    @tool("publish_render")
    async def publish_render_(ctx: Context, stage: str) -> dict:
        def run(change, a):
            st = stage_of(change, a)
            if st is None or st["stage"] != stage:
                raise DraftError("stage_readonly", f"You publish your own stage, not {stage}.")
            return publish_render(store, interview, change, stage)
        return call(ctx, run)

    if feedback is not None:
        @tool("feedback_list")
        async def feedback_list(ctx: Context, status: str | None = "open") -> dict:
            def run(change, a):
                st = stage_of(change, a)
                return {"feedback": feedback.list(change, st["stage"] if st else None, status)}
            return call(ctx, run)

        @tool("feedback_raise")
        async def feedback_raise(ctx: Context, stage: str, points: list[dict[str, Any]]) -> dict:
            return call(ctx, lambda change, a: feedback.raise_(a, change, stage, points))

        @tool("feedback_addressed")
        async def feedback_addressed(ctx: Context, feedback_path: str, points: list[str],
                                     note: str) -> dict:
            return call(ctx, lambda change, a: feedback.addressed(a, change, feedback_path,
                                                                  points, note))

    @tool("question_link")
    async def question_link(ctx: Context, id: str, sections: list[dict[str, str]],
                            unlink: bool = False) -> dict:
        return call(ctx, lambda change, a: interview.link(a, change, id, sections, unlink))

    return server
