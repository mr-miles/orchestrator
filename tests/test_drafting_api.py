"""The drafting tools on /drafting/mcp and the browser's /api/changes/{cid}/drafts routes
(docs/drafting-workspace 07, 11)."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path

import httpx
from drafting_fixtures import REG, ROOT
from engine_harness import Flow, scenario
from starlette.testclient import TestClient

from legion_orch.drafting import DraftStore
from legion_orch.drafting.descriptions import DESCRIPTIONS
from legion_orch.drafting.mcp import DRAFTING_TOOLS, SERVED, build_drafting_mcp
from legion_orch.server.web import build_app, build_mcp_app

C = "c1"
TOKENS = {"tok-explore": (C, "explore", "explorer", "run-1"),
          "tok-impl": (C, "build-1", "implementer", "run-2")}


def mcp_client(tmp_path: Path):
    store = DraftStore(sqlite3.connect(tmp_path / "s.db", check_same_thread=False),
                       threading.RLock(), REG)
    store.create_workspace(C)
    store.open_stage(C, "intent", "explore")

    def caller(req):
        return TOKENS.get(req.headers.get("authorization", "").removeprefix("Bearer "))
    app = build_drafting_mcp(store, caller).streamable_http_app(
        streamable_http_path="/drafting/mcp", stateless_http=True, json_response=True)
    return store, app


def rpc(client: TestClient, method: str, params: dict, token: str = "tok-explore") -> dict:
    r = client.post("/drafting/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method,
                                           "params": params},
                    headers={"authorization": f"Bearer {token}",
                             "accept": "application/json, text/event-stream",
                             "mcp-protocol-version": "2025-06-18"})
    assert r.status_code == 200, r.text
    return r.json()


def tool(client: TestClient, name: str, token: str = "tok-explore", **args) -> dict:
    res = rpc(client, "tools/call", {"name": name, "arguments": args}, token)["result"]
    if res.get("isError"):
        return {"tool_error": res["content"][0]["text"]}
    return res.get("structuredContent") or json.loads(res["content"][0]["text"])


# ----------------------------------------------------------------------------------- MCP
def test_tools_are_listed_with_the_spec_descriptions(tmp_path):
    _, app = mcp_client(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        listed = rpc(c, "tools/list", {})["result"]["tools"]
    assert {t["name"] for t in listed} == set(SERVED)
    assert all(t["description"] == DESCRIPTIONS[t["name"]] for t in listed)
    assert set(DRAFTING_TOOLS) == set(SERVED)


def test_descriptions_match_spec_07():
    spec = (ROOT / "docs/drafting-workspace/07-drafting-tools.md").read_text()
    table = spec[spec.index("## Registered descriptions"):spec.index("## User-only operations")]
    rows = dict(re.findall(r'^\| `([a-z_]+)` \| "(.*)" \|$', table, re.M))
    assert {k: v.replace('\\"', '"') for k, v in rows.items()} == DESCRIPTIONS


def test_an_agent_drafts_through_the_tools(tmp_path):
    store, app = mcp_client(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        ov = tool(c, "draft_overview")
        assert ov["your_stage"] == "intent" and ov["since_last_turn"]["edits"] == []
        out = tool(c, "section_set", doc="intent", section="outcomes",
                   content="- Month-end in three days", if_hash=None)
        assert out["ok"] and out["hashes"]["outcomes"]
        got = tool(c, "draft_read", doc="intent", sections=["outcomes"])
        assert got["sections"][0]["content"] == "- **O-1** Month-end in three days"
        out = tool(c, "section_edit", doc="intent", section="outcomes",
                   edits=[{"find": "three", "replace": "3"}])
        assert out["ok"]
        refused = tool(c, "section_set", doc="intent", section="outcomes", content="x", if_hash=None)
        assert refused["ok"] is False and refused["error"]["code"] == "conflict"
        assert refused["error"]["data"]["current_content"].endswith("Month-end in 3 days")
        assert tool(c, "notes_append", text="- fact (Q-1)")["ok"]
        assert tool(c, "focus", doc="intent", section="why")["until"]
        assert tool(c, "activity_post", text="Wrote Outcomes from your answers")["ok"]
        assert tool(c, "stage_check", stage="intent")["complete"] is False
        assert tool(c, "draft_schema", doc="intent")["schema"] == "intent"
        assert tool(c, "comments_list")["threads"] == []
        # a role that doesn't draft gets a tool error, not a refusal
        assert "drafting roles" in tool(c, "draft_overview", token="tok-impl")["tool_error"]
        assert "no live run" in tool(c, "draft_overview", token="nobody")["tool_error"]
    assert store.history(C)[0]["actor"]["turn_id"] == "run-1"


def test_the_person_s_edits_reach_since_last_turn(tmp_path):
    store, app = mcp_client(tmp_path)
    from legion_orch.drafting import Actor
    store.section_set(Actor.user("sam", "t"), C, "intent", "why", "Their words.", None)
    store.comment_start(Actor.user("sam", "t"), C, "intent", "why", "What does this mean?")
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        since = tool(c, "draft_overview")["since_last_turn"]
    assert [e["section"] for e in since["edits"]] == ["why"]
    assert since["comments"][0]["text"] == "What does this mean?"


# ---------------------------------------------------------------------------------- REST
def drafts_for(f: Flow) -> DraftStore:
    """The flow's controller with drafts over the drafting schemas (not in assets until M4)."""
    f.ctl.drafts = DraftStore(sqlite3.connect(f.tmp / "drafts.db", check_same_thread=False),
                              threading.RLock(), REG)
    f.ctl.drafts.create_workspace(f.ce.cid)
    f.ctl.drafts.open_stage(f.ce.cid, "intent", "explore")
    return f.ctl.drafts


@scenario()
async def test_rest_reads_edits_locks_and_comments(f: Flow):
    store = drafts_for(f)
    base = f"/api/changes/{f.ce.cid}/drafts"
    who = {"approver": "sam", "client_id": "tab-1"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=build_app(f.ctl)),
                                 base_url="http://op") as c:
        ov = (await c.get(base)).json()
        assert ov["stages"][0] == {"stage": "intent", "state": "drafting", "mode": "explore",
                                   "ticket_id": "explore", "needs_review": False, "progress": 0.0}
        lk = (await c.post(f"{base}/docs/intent/sections/why/lock", json=who)).json()
        assert lk["holder"]["id"] == "sam"
        other = await c.post(f"{base}/docs/intent/sections/why/lock",
                             json={"approver": "sam", "client_id": "tab-2"})
        assert other.status_code == 409 and other.json()["error"]["data"]["same_user"] is True
        r = await c.put(f"{base}/docs/intent/sections/why",
                        json=who | {"content": "Their words.", "if_hash": None})
        assert r.status_code == 200 and r.json()["ok"]
        r = await c.request("DELETE", f"{base}/docs/intent/sections/why/lock", json=who)
        assert r.status_code == 200
        r = await c.put(f"{base}/docs/intent/sections/why", json=who | {"content": "x", "if_hash": None})
        assert r.status_code == 409 and r.json()["error"]["code"] == "conflict"
        doc = (await c.get(f"{base}/docs/intent", params={"sections": "why"})).json()
        assert doc["sections"][0]["content"] == "Their words."
        assert (await c.get(f"{base}/docs/intent/schema")).json()["schema"] == "intent"
        assert (await c.get(f"{base}/docs/nope")).status_code == 404
        th = (await c.post(f"{base}/comments", json=who | {"doc": "intent", "section": "why",
                                                        "text": "Is this right?"})).json()
        tid = th["thread"]["thread"]
        await c.post(f"{base}/comments/{tid}/reply", json=who | {"text": "Yes."})
        await c.post(f"{base}/comments/{tid}/resolve", json=who)
        assert (await c.get(f"{base}/comments")).json()["threads"] == []
        assert (await c.post(f"{base}/stages/intent/mode", json=who | {"mode": "draft_first"})
                ).json()["mode"] == "draft_first"
        hist = (await c.get(f"{base}/history", params={"doc": "intent"})).json()["changes"]
        saved = next(h for h in hist if h["kind"] == "section_set")
        assert saved["actor"]["id"] == "sam" and hist[0]["kind"] == "comment_resolved"
    assert store.read(f.ce.cid, "intent", ["why"])["sections"][0]["last_actor"]["kind"] == "user"


@scenario()
async def test_rest_writes_need_the_operator_token_when_set(f: Flow):
    drafts_for(f)
    f.ctl.cfg.server.operator_token = "secret"
    base = f"/api/changes/{f.ce.cid}/drafts"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=build_app(f.ctl)),
                                 base_url="http://op") as c:
        r = await c.put(f"{base}/docs/intent/sections/why", json={"content": "x", "if_hash": None})
        assert r.status_code == 403
        assert (await c.get(base)).status_code == 200


@scenario()
async def test_the_agent_listener_serves_both_mcp_endpoints(f: Flow):
    app = await build_mcp_app(f.ctl)
    paths = {r.path for r in app.routes}
    assert {"/mcp", "/drafting/mcp"} <= paths
