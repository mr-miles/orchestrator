"""Drafting events on the change stream: ids, the replay ring and the snapshot
(docs/drafting-workspace 11 § Event stream)."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import threading

import pytest
from drafting_fixtures import REG
from engine_harness import Flow, scenario

from legion_orch.drafting import Actor, DraftStore, Interview
from legion_orch.drafting.events import DraftEvents
from legion_orch.drafting.feedback import Feedback
from legion_orch.server.web import build_app

C = "c1"
USER = Actor.user("sam", "tab-1")
AGENT = Actor.agent("explorer", "explore", turn_id="t1")


@pytest.fixture
def env(tmp_path):
    store = DraftStore(sqlite3.connect(tmp_path / "s.db", check_same_thread=False),
                       threading.RLock(), REG)
    iv = Interview(store)
    fb = Feedback(store)
    bumps = []
    ev = DraftEvents(store, interview=iv, feedback=fb, notify=lambda: bumps.append(1),
                     ring=50, epoch="e1")
    store.create_workspace(C, "make invoices less painful")
    store.open_stage(C, "intent", "explore")
    return store, iv, fb, ev, bumps


def put(store, actor, text: str, section: str = "why") -> dict:
    h = store.read(C, "intent", [section])["sections"][0]["hash"] or None
    return store.section_set(actor, C, "intent", section, text, h)


def names(events) -> list[str]:
    return [n for _, n, _ in events]


def test_a_save_carries_the_sections_and_the_tab(env):
    store, _, _, ev, bumps = env
    mark = ev.last_id(C)
    put(store, USER, "Month-end takes too long.")
    got = ev.after(C, mark)
    assert names(got) == ["doc_changed", "doc_index"]
    _, _, d = got[0]
    assert d["doc"] == "intent" and d["client_id"] == "tab-1"
    assert [s["key"] for s in d["sections"]] == ["why"]
    assert d["sections"][0]["content"] == "Month-end takes too long." and d["sections"][0]["hash"]
    assert d["changes"][0]["kind"] == "section_set" and 0 < d["progress"] < 1
    assert bumps
    # the agent's change has no tab; the index isn't repeated when nothing in it moved
    mark = ev.last_id(C)
    put(store, AGENT, "Month-end takes four days.")
    got = ev.after(C, mark)
    assert names(got) == ["doc_changed"] and "client_id" not in got[0][2]


def test_ids_replay_and_when_a_snapshot_is_needed(env):
    store, _, _, ev, _ = env
    first = ev.last_id(C)
    assert first.startswith("e1:")
    put(store, USER, "One.")
    put(store, USER, "Two.")
    got = ev.after(C, first)
    seqs = [int(i.split(":")[1]) for i, _, _ in got]
    assert seqs == sorted(seqs) and seqs[0] == int(first.split(":")[1]) + 1
    assert ev.after(C, ev.last_id(C)) == []
    assert ev.after(C, None) is None                    # first connect
    assert ev.after(C, "other:3") is None               # the controller restarted
    assert ev.after(C, "e1:99999") is None              # from the future
    for n in range(60):                                 # the ring (50) moves on
        put(store, USER, f"Take {n}.")
    assert ev.after(C, first) is None


def test_locks_focus_comments_questions_and_stages(env):
    store, iv, fb, ev, _ = env
    mark = ev.last_id(C)
    store.lock_acquire(USER, C, "intent", "why")
    store.lock_release(USER, C, "intent", "why")
    store.focus(AGENT, C, "intent", "who")
    got = ev.after(C, mark)
    assert names(got) == ["lock_changed", "lock_changed", "focus_changed"]
    assert got[0][2]["holder"]["id"] == "sam" and "holder" not in got[1][2]
    assert got[2][2] == got[2][2] | {"doc": "intent", "section": "who", "turn_id": "t1"}

    mark = ev.last_id(C)
    th = store.comment_start(USER, C, "intent", "why", "Is this right?")["thread"]
    store.comment_reply(AGENT, C, th["thread"], "Yes.", resolve=True)
    got = ev.after(C, mark)
    assert [n for n in names(got) if n.startswith("comment")] == ["comment_added", "comment_changed"]
    assert [d for _, n, d in got if n == "comment_changed"][0]["thread"]["status"] == "resolved"

    mark = ev.last_id(C)
    iv.ask(AGENT, C, [{"title": "Who?", "body": "Who closes the month?", "kind": "free_text",
                       "sections": [{"doc": "intent", "section": "who"}]}])
    got = ev.after(C, mark)
    added = [d for _, n, d in got if n == "question_added"]
    assert added[0]["question"]["id"] == "Q-1" and added[0]["question"]["hash"]
    q = added[0]["question"]
    mark = ev.last_id(C)
    iv.answer(USER, C, "Q-1", {"text": "The finance lead."}, q["hash"])
    assert "question_changed" in names(ev.after(C, mark))

    mark = ev.last_id(C)
    store.set_stage(C, "intent", state="publishing")
    got = ev.after(C, mark)
    st = [d for _, n, d in got if n == "stage_state"]
    assert st == [st[0]] and st[0]["stage"] == "intent" and st[0]["state"] == "publishing"
    assert "doc_index" in names(got)

    mark = ev.last_id(C)
    fb.received(C, "intent", "intake", "feedback/intent-1.md", [{"text": "Who signs off?"}])
    got = [d for _, n, d in ev.after(C, mark) if n == "feedback_changed"]
    assert got[0]["feedback"]["points"][0]["text"] == "Who signs off?"

    mark = ev.last_id(C)
    store.activity_post(AGENT, C, "Drafted the outcomes.", "intent", "outcomes")
    got = ev.after(C, mark)
    assert got[0][1] == "activity" and got[0][2]["text"] == "Drafted the outcomes."


def test_turn_states_name_the_stage_and_ticket(env):
    _, _, _, ev, _ = env
    mark = ev.last_id(C)
    ev.turn_state(C, "intent", None, None, "waking")
    ev.turn_state(C, None, "explore", "r0007", "progress", "Reading your answers")
    ev.turn_state(C, None, "nope", "r0008", "started")          # not a drafting ticket
    got = ev.after(C, mark)
    assert [(d["stage"], d["ticket"], d["state"]) for _, _, d in got] == [
        ("intent", "explore", "waking"), ("intent", "explore", "progress")]
    assert got[1][2]["message"] == "Reading your answers"


def test_the_snapshot(env):
    store, iv, _, ev, _ = env
    put(store, USER, "One.")
    store.lock_acquire(USER, C, "intent", "who")
    snap = ev.snapshot(C, "intent")
    assert snap["overview"]["stages"][0]["stage"] == "intent"
    assert snap["doc"]["doc"] == "intent" and snap["locks"][0]["section"] == "who"
    assert snap["questions"] == [] and snap["comments"] == [] and snap["feedback"] == []
    assert ev.snapshot(C, "nope")["doc"] is None
    assert ev.snapshot("unknown") is None


# ------------------------------------------------------------------------- the stream
async def sse(app, path: str, headers: dict | None = None, *, until) -> list[tuple]:
    """Drive the ASGI app's event stream until ``until(events)``; the (id, event, data) of
    every event, comment lines dropped."""
    gone = asyncio.Event()
    body: list[str] = []
    events: list[tuple] = []

    async def receive():
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(msg):
        if msg["type"] != "http.response.body":
            return
        body.append(msg.get("body", b"").decode())
        text = "".join(body)
        events.clear()
        for block in text.split("\n\n"):
            got = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line
                       and not line.startswith(":"))
            if "event" in got:
                events.append((got.get("id"), got["event"], json.loads(got["data"])))
        if until(events):
            gone.set()

    path, _, query = path.partition("?")
    scope = {"type": "http", "method": "GET", "path": path, "raw_path": path.encode(),
             "query_string": query.encode(), "root_path": "", "scheme": "http",
             "server": ("op", 80), "client": ("127.0.0.1", 1), "http_version": "1.1",
             "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
             + [(b"host", b"op")]}
    await asyncio.wait_for(app(scope, receive, send), 10)
    return events


@scenario(intent=False)
async def test_the_change_stream_sends_a_snapshot_then_replays(f: Flow):
    app = build_app(f.ctl)
    cid = f.ce.cid
    url = f"/api/changes/{cid}/events?doc=intent"
    got = await sse(app, url, until=lambda e: any(n == "drafts_snapshot" for _, n, _ in e))
    assert [n for _, n, _ in got][:3] == ["changes", "attention", "state"]   # as before
    snap = next(e for e in got if e[1] == "drafts_snapshot")
    assert snap[0] == f.ctl.draft_events.last_id(cid) and snap[2]["doc"]["doc"] == "intent"

    # a reconnect with the last id gets what it missed, not a snapshot
    user = Actor.user("sam", "tab-1")
    f.ctl.drafts.section_set(user, cid, "intent", "why", "Month-end takes too long.", None)
    got = await sse(app, url, {"Last-Event-ID": snap[0]},
                    until=lambda e: any(n == "doc_changed" for _, n, _ in e))
    drafting = [(i, n) for i, n, _ in got if i]
    assert drafting[0][1] == "doc_changed" and "drafts_snapshot" not in [n for _, n in drafting]

    # after a restart (another epoch) a snapshot again
    got = await sse(app, url, {"Last-Event-ID": "old:12"},
                    until=lambda e: any(n == "drafts_snapshot" for _, n, _ in e))
    snap = next(e for e in got if e[1] == "drafts_snapshot")
    assert snap[2]["doc"]["sections"][0]["key"] == "why" or snap[2]["doc"]["sections"]


@scenario(intent=False)
async def test_events_arrive_while_connected(f: Flow):
    app = build_app(f.ctl)
    cid = f.ce.cid
    user = Actor.user("sam", "tab-1")

    async def edit():
        await asyncio.sleep(0.3)
        f.ctl.drafts.lock_acquire(user, cid, "intent", "why")
    task = asyncio.create_task(edit())
    got = await sse(app, f"/api/changes/{cid}/events",
                    until=lambda e: any(n == "lock_changed" for _, n, _ in e))
    await task
    lk = next(d for _, n, d in got if n == "lock_changed")
    assert lk["section"] == "why" and lk["client_id"] == "tab-1"


@scenario(intent=False)
async def test_the_drafts_list_and_a_stage_s_blockers(f: Flow):
    import httpx
    app = build_app(f.ctl)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://op") as c:
        rows = (await c.get("/api/drafts")).json()["drafts"]
        row = next(r for r in rows if r["change"] == f.ce.cid)
        assert row["stage"] == "intent" and row["state"] == "drafting"
        assert row["waiting"] in ("agent", "questions")
        check = (await c.get(f"/api/changes/{f.ce.cid}/drafts/stages/intent/check")).json()
        assert check["complete"] is False
        assert any("hasn't been written yet" in i["message"] for i in check["issues"])
