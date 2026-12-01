"""History, undo, restore, bookmarks, highlights, turn summaries and the published activity
(docs/drafting-workspace/10)."""
from __future__ import annotations

import json
import sqlite3
import threading

import pytest
from drafting_fixtures import INTENT, REG
from hypothesis import given, settings
from hypothesis import strategies as st
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.testclient import TestClient
from test_drafting_store import Clock, err, sections_of

from legion_orch.drafting import Actor, DraftError, DraftStore, Interview
from legion_orch.drafting.events import DraftEvents
from legion_orch.drafting.feedback import Feedback
from legion_orch.drafting.history import History, display_text, word_diff
from legion_orch.drafting.web import STATUS, drafting_routes

C = "c1"
T1 = Actor.agent("explorer", "explore", turn_id="t1")
T2 = Actor.agent("explorer", "explore", turn_id="t2")
INTAKE = Actor.agent("intake", "intake", turn_id="t9")
USER = Actor.user("sam", "tab-1")
OTHER = Actor.user("kim", "tab-9")
SECTIONS = sections_of(INTENT)


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    s = DraftStore(sqlite3.connect(tmp_path / "s.db", check_same_thread=False), threading.RLock(),
                   REG, clock=clock)
    s.create_workspace(C)
    s.open_stage(C, "intent", "explore", titles={"intent": "Invoices"})
    i = Interview(s)
    f = Feedback(s)
    return s, i, History(s, i), clock, f


def content(s: DraftStore, key: str, doc: str = "intent") -> str:
    return s.read(C, doc, [key])["sections"][0]["content"]


def hash_of(s: DraftStore, key: str, doc: str = "intent") -> str:
    return s.read(C, doc, [key])["sections"][0]["hash"]


def last(s: DraftStore, **match) -> dict:
    return next(r for r in s.history(C, limit=10_000)
                if all(r.get(k) == v for k, v in match.items()))


# =============================================================================== diffs
def test_display_text_hides_the_markdown():
    assert display_text("- **O-1** Month-end in *three* days\n- See [the plan](https://x.y)") == \
        "• O-1 Month-end in three days\n• See the plan"
    assert display_text("| a | b |\n|---|---|\n| `c` | d |") == "| a | b |\n| c | d |"


def test_word_diff_marks_words_and_rewrites():
    d = word_diff("Month-end takes five working days.", "Month-end takes three working days.")
    assert d["rewritten"] is False
    assert ["del", "five"] in d["diff"] and ["ins", "three"] in d["diff"]
    assert word_diff("Short.", "Something else entirely, said quite differently now.")["rewritten"]
    assert word_diff("", "New text")["rewritten"] is False         # written, not rewritten
    # spaces between two changed words go with the change
    assert word_diff("a x y b", "a p q b")["diff"] == [["eq", "a "], ["del", "x y"], ["ins", "p q"],
                                                       ["eq", " b"]]


words = st.lists(st.sampled_from(["month", "end", "five", "three", "days", ",", ".", "**O-1**",
                                  "\n", "- ", "  "]), max_size=25).map(" ".join)


@settings(max_examples=200, deadline=None)
@given(words, words)
def test_word_diff_spells_both_versions(a, b):
    d = word_diff(a, b)["diff"]
    assert "".join(t for op, t in d if op != "ins") == display_text(a)
    assert "".join(t for op, t in d if op != "del") == display_text(b)


# ================================================================================ undo
def test_undo_a_section_change_and_its_guard(env):
    s, _, hist, *_ = env
    s.section_set(T1, C, "intent", "why", "Month-end takes five days.", None)
    s.section_set(T2, C, "intent", "why", "Month-end takes three days.", hash_of(s, "why"))
    target = last(s, kind="section_set", section="why")
    out = hist.undo_change(USER, C, target["id"])
    assert out["ok"] and content(s, "why") == "Month-end takes five days."
    undo = s.history(C, limit=1)[0]
    assert undo["undo_of"] == target["id"] and undo["actor"]["id"] == "sam"
    # the first change isn't current any more: refused, nothing written
    first = last(s, kind="section_set", section="why", before=None)
    s.section_set(USER, C, "intent", "why", "My words.", hash_of(s, "why"))
    rev = s._rev(C)
    e = err(hist.undo_change, USER, C, first["id"])
    assert e.code == "undo_stale" and e.message.startswith("This has changed since")
    assert s._rev(C) == rev
    # an undo can itself be undone (redo)
    mine = s.history(C, limit=1)[0]
    hist.undo_change(USER, C, mine["id"])
    assert content(s, "why") == "Month-end takes five days."


def test_undo_brings_back_a_removed_item_with_its_id(env):
    s, _, hist, *_ = env
    s.section_set(T1, C, "intent", "outcomes", "- First\n- Second", None)
    s.section_set(T1, C, "intent", "outcomes", "- **O-1** First", hash_of(s, "outcomes"))
    assert "O-2" in s._doc(C, "intent")["retired_ids"]
    hist.undo_change(USER, C, s.history(C, limit=1)[0]["id"])
    assert content(s, "outcomes") == "- **O-1** First\n- **O-2** Second"
    assert "O-2" not in s._doc(C, "intent")["retired_ids"]
    # undoing the first write retires both ids for good
    s.section_set(T1, C, "intent", "outcomes", "- **O-1** First\n- **O-2** Second\n- Third",
                  hash_of(s, "outcomes"))
    hist.undo_change(USER, C, s.history(C, limit=1)[0]["id"])
    assert "O-3" in s._doc(C, "intent")["retired_ids"]
    out = s.section_set(T1, C, "intent", "outcomes", "- **O-1** First\n- **O-2** Second\n- Fourth",
                        hash_of(s, "outcomes"))
    assert out["ok"] and content(s, "outcomes").endswith("**O-4** Fourth")


def test_undo_blocks_added_removed_retitled(env):
    s, _, hist, *_ = env
    s.open_stage(C, "requirements", "intake")
    s.set_stage(C, "intent", state="accepted")
    s.block_add(INTAKE, C, "requirements", "Match on arrival", {"statement": "Invoices match."})
    added = last(s, kind="block_added")
    s.block_retitle(INTAKE, C, "requirements", "REQ-1", "Match invoices on arrival")
    hist.undo_change(USER, C, last(s, kind="block_retitled")["id"])
    assert s.read(C, "requirements")["blocks"][0]["title"] == "Match on arrival"
    # an added block with later changes can't be taken away
    assert err(hist.undo_change, USER, C, added["id"]).code == "undo_stale"
    s.block_retire(INTAKE, C, "requirements", "REQ-1", "duplicate")
    retired = last(s, kind="block_retired")
    hist.undo_change(USER, C, retired["id"])
    doc = s.read(C, "requirements")
    assert [b["id"] for b in doc["blocks"]] == ["REQ-1"] and "REQ-1" not in s._doc(
        C, "requirements")["retired_ids"]
    assert content(s, "REQ-1.statement", "requirements") == "Invoices match."
    assert s.history(C, limit=1)[0]["kind"] == "block_restored"
    # undoing it twice: the block is back already
    assert err(hist.undo_change, USER, C, retired["id"]).code == "undo_stale"
    # a fresh block, untouched since: undo removes it, and its id stays retired
    s.block_add(INTAKE, C, "requirements", "Flag no-PO invoices", {"statement": "Flagged."})
    hist.undo_change(USER, C, last(s, kind="block_added", section="REQ-2")["id"])
    assert [b["id"] for b in s.read(C, "requirements")["blocks"]] == ["REQ-1"]
    assert s.block_add(INTAKE, C, "requirements", "Another")["id"] == "REQ-3"


def test_undo_answers_and_questions(env):
    s, i, hist, *_ = env
    i.ask(T1, C, [{"title": "Who closes the month?", "body": "b", "kind": "free_text",
                   "sections": [{"doc": "intent", "section": "who"}]},
                  {"title": "Anything else?", "body": "b", "kind": "free_text", "sections": []}])
    hq = i.questions(C)["Q-1"]["hash"]
    i.answer(USER, C, "Q-1", {"text": "The ops lead."}, hq)
    hist.undo_change(USER, C, last(s, kind="question_answered")["id"])
    q = i.questions(C)["Q-1"]
    assert q["status"] == "open" and "answer" not in q
    assert s.history(C, limit=1)[0]["kind"] == "question_reopened"
    # once the agent has worked the answer in, undo says to change the answer instead
    i.answer(USER, C, "Q-1", {"text": "The ops lead."}, q["hash"])
    s.section_set(T1, C, "intent", "who", SECTIONS["who"], None)
    i.incorporated(T1, C, "Q-1", [{"doc": "intent", "section": "who"}])
    e = err(hist.undo_change, USER, C, last(s, kind="question_answered")["id"])
    assert e.code == "undo_incorporated" and "Change answer" in e.message
    # undoing an agent's question withdraws it, while it's unanswered
    hist.undo_change(USER, C, last(s, kind="question_asked", section="Q-2")["id"])
    assert i.questions(C)["Q-2"]["status"] == "withdrawn"
    assert err(hist.undo_change, USER, C, last(s, kind="question_asked", section="Q-1")["id"]
               ).code == "undo_stale"


def test_undo_refusals(env):
    s, _, hist, *_ = env
    s.section_set(T1, C, "intent", "why", "Five days.", None)
    target = last(s, kind="section_set", section="why")
    assert err(hist.undo_change, T1, C, target["id"]).code == "user_only"
    assert err(hist.undo_change, USER, C, last(s, kind="stage_opened")["id"]).code == "not_undoable"
    assert err(hist.undo_change, USER, C, "dc_nope").code == "unknown_change_record"
    # another tab is editing the section
    s.lock_acquire(OTHER, C, "intent", "why")
    assert err(hist.undo_change, USER, C, target["id"]).code == "section_locked"
    s.lock_release(OTHER, C, "intent", "why")
    # not while the stage is published or accepted: Reopen first
    s.set_stage(C, "intent", state="awaiting_signoff")
    assert err(hist.undo_change, USER, C, target["id"]).code == "stage_readonly"


def test_undo_turn_is_all_or_nothing(env):
    s, i, hist, *_ = env
    s.section_set(T1, C, "intent", "summary", "Before.", None)
    s.section_set(T1, C, "intent", "outcomes", "- Three days", None)
    rev0 = s._rev(C)
    s.section_set(T2, C, "intent", "summary", "After, once.", hash_of(s, "summary"))
    s.section_set(T2, C, "intent", "summary", "After, twice.", hash_of(s, "summary"))
    s.section_set(T2, C, "intent", "why", "Month-end takes five days.", None)
    s.section_set(T2, C, "intent", "outcomes", "- **O-1** Three days\n- No overtime",
                  hash_of(s, "outcomes"))
    i.ask(T2, C, [{"title": "Who?", "body": "b", "kind": "free_text", "sections": []}])
    s.activity_post(T2, C, "Tightened the summary.")
    groups = hist.history(C)["groups"]
    turn = next(g for g in groups if g["turn_id"] == "t2")
    assert turn["undo_turn"] == {"ok": True}
    assert turn["summary"]["headline"] == "Agent changed 1 document · asked 1 question"
    assert turn["summary"]["docs"][0]["items"] == ["Summary rewritten", "Why written",
                                                   "Outcomes edited"]
    # the person edits one of them since: the whole undo is refused, nothing changes
    s.section_set(USER, C, "intent", "why", "Five long days.", hash_of(s, "why"))
    rev = s._rev(C)
    assert err(hist.undo_turn, USER, C, "t2").code == "undo_stale"
    assert s._rev(C) == rev and content(s, "summary") == "After, twice."
    assert hist.history(C)["groups"][1]["undo_turn"]["ok"] is False
    # put back, the turn undoes as a whole: each part as it was before the turn
    hist.undo_change(USER, C, s.history(C, limit=1)[0]["id"])
    out = hist.undo_turn(USER, C, "t2")
    assert out["ok"] and len(out["records"]) == 4
    assert content(s, "summary") == "Before." and content(s, "why") == ""
    assert content(s, "outcomes") == "- **O-1** Three days"
    assert i.questions(C)["Q-1"]["status"] == "withdrawn"
    assert {r["actor"]["call_id"] for r in s.history(C, limit=4)} == {
        s.history(C, limit=1)[0]["actor"]["call_id"]}
    assert all(r["rev"] > rev0 for r in s.history(C, limit=4))
    assert err(hist.undo_turn, USER, C, "t-none").code == "unknown_turn"


def test_undo_turn_restores_a_removed_block_and_reopens_feedback(env):
    s, _, hist, _, fb = env
    s.open_stage(C, "requirements", "intake")
    s.set_stage(C, "intent", state="accepted")
    s.block_add(INTAKE, C, "requirements", "Match", {"statement": "Invoices match."})
    fb.received(C, "requirements", "planner", "tickets/plan/feedback/1.md", [{"text": "Vague."}])
    t = Actor.agent("intake", "intake", turn_id="t10")
    s.section_set(t, C, "requirements", "REQ-1.statement", "Invoices match on arrival.",
                  hash_of(s, "REQ-1.statement", "requirements"))
    s.block_retire(t, C, "requirements", "REQ-1", "merged")
    s.block_add(t, C, "requirements", "Merged", {"statement": "All of it."})
    fb.addressed(t, C, "tickets/plan/feedback/1.md", ["P-1"], "Merged them.")
    hist.undo_turn(USER, C, "t10")
    doc = s.read(C, "requirements")
    assert [b["id"] for b in doc["blocks"]] == ["REQ-1"]
    assert content(s, "REQ-1.statement", "requirements") == "Invoices match."
    assert fb.list(C, "requirements", "open")[0]["points"][0]["addressed"] is False
    assert "REQ-2" in s._doc(C, "requirements")["retired_ids"]


def test_restore_an_older_version(env):
    s, _, hist, *_ = env
    s.section_set(T1, C, "intent", "why", "Version one.", None)
    v1 = s._rev(C)
    s.section_set(T1, C, "intent", "why", "Version two.", hash_of(s, "why"))
    s.section_set(USER, C, "intent", "why", "Version three.", hash_of(s, "why"))
    assert hist.content_at(C, "intent", "why", v1) == "Version one."
    out = hist.restore(USER, C, "intent", "why", v1)
    assert out["ok"] and content(s, "why") == "Version one."
    r = s.history(C, limit=1)[0]
    assert r["kind"] == "section_set" and r["detail"] == {"restored_from": v1} and "undo_of" not in r
    assert hist.restore(USER, C, "intent", "why", v1)["records"] == []      # already that
    assert err(hist.restore, USER, C, "intent", "why", 10_000).code == "invalid"
    assert hist.restore(USER, C, "intent", "why", 0)["ok"] and content(s, "why") == ""


# ===================================================================== bookmarks, highlights
def test_unread_and_highlights_since_last_seen(env):
    s, _, hist, *_ = env
    s.section_set(T1, C, "intent", "why", "Month-end takes five working days.", None)
    assert hist.unread("sam", C) == ["intent"]
    assert hist.changes_since("sam", C, "intent")["seen_rev"] is None     # never looked: no marks
    hist.seen("sam", C, "intent", s._rev(C))
    assert hist.unread("sam", C) == []
    seen = s._rev(C)
    s.section_set(T1, C, "intent", "why", "Month-end takes three working days.", hash_of(s, "why"))
    s.section_set(USER, C, "intent", "summary", "Mine.", None)
    s.section_set(T1, C, "intent", "outcomes", "- Three days", None)
    assert hist.unread("sam", C) == ["intent"] and hist.unread("kim", C) == ["intent"]
    got = hist.changes_since("sam", C, "intent")
    assert got["seen_rev"] == seen
    keys = [x["key"] for x in got["sections"]]
    assert keys == ["why", "outcomes"]                                   # not their own
    why = got["sections"][0]
    assert ["del", "five"] in why["diff"] and why["by"] == [{"kind": "agent", "id": "explorer"}]
    assert got["sections"][1]["diff"] == [["ins", "• O-1 Three days"]]
    # a bookmark only moves forward; the last change being theirs isn't unread
    hist.seen("sam", C, "intent", 1)
    assert hist.bookmarks("sam", C)["intent"] == seen
    hist.seen("sam", C, "intent", s._rev(C))
    s.section_set(USER, C, "intent", "summary", "Mine again.", hash_of(s, "summary"))
    assert hist.unread("sam", C) == []


def test_highlights_show_a_removed_block_that_can_be_restored(env):
    s, _, hist, *_ = env
    s.open_stage(C, "requirements", "intake")
    s.set_stage(C, "intent", state="accepted")
    s.block_add(INTAKE, C, "requirements", "Match", {"statement": "Invoices match."})
    hist.seen("sam", C, "requirements", s._rev(C))
    s.block_retire(INTAKE, C, "requirements", "REQ-1", "duplicate")
    got = hist.changes_since("sam", C, "requirements")
    assert got["removed"][0] | {"change_id": "x", "at": "x"} == {
        "block": "REQ-1", "title": "Match", "change_id": "x", "at": "x",
        "by": {"kind": "agent", "id": "intake"}, "undo": {"ok": True}}


# ====================================================================== history and summaries
def test_history_groups_turns_and_sessions(env):
    s, _, hist, clock, _ = env
    s.section_set(T1, C, "intent", "why", "Five days.", None)
    s.section_set(USER, C, "intent", "summary", "Mine.", None)
    clock.t += 60
    s.section_set(USER, C, "intent", "summary", "Mine, again.", hash_of(s, "summary"))
    clock.t += 3600
    s.section_set(USER, C, "intent", "summary", "Later.", hash_of(s, "summary"))
    got = hist.history(C, doc="intent")
    kinds = [(g["kind"], len(g["records"])) for g in got["groups"]]
    assert kinds[:3] == [("session", 1), ("session", 2), ("turn", 1)]
    sess = got["groups"][1]
    assert sess["summary"]["headline"] == "sam changed 1 document"
    rec = sess["records"][0]
    assert rec["label"] == "Summary" and rec["undo"]["ok"] is False and "diff" in rec
    assert got["groups"][0]["records"][0]["undo"] == {"ok": True}
    paged = hist.history(C, doc="intent", limit=1)
    assert paged["more"] and paged["next_before_rev"] == paged["groups"][0]["from_rev"]
    assert hist.history(C, doc="intent", before_rev=paged["next_before_rev"], limit=1
                        )["groups"][0]["records"][0]["after"] == "Mine, again."


def test_the_agent_hears_of_undos_and_turn_summaries_go_on_the_stream(env):
    s, i, hist, *_ = env
    ev = DraftEvents(s, interview=i, history=hist, epoch="e1")
    s.section_set(T1, C, "intent", "why", "Five days.", None)
    hist.undo_change(USER, C, s.history(C, limit=1)[0]["id"])
    since = s.since(C, 0)["edits"]
    assert since[-1]["undo_of"] and since[-1]["actor"]["id"] == "sam"
    ev.turn_state(C, "intent", None, "t1", "finished")
    data = ev.after(C, "e1:0")[-1][2]
    assert data["summary"]["headline"] == "Agent changed 1 document"
    undo_events = [e for e in ev.after(C, "e1:0") if e[1] == "doc_changed"]
    assert undo_events[-1][2]["changes"][0]["undo_of"]


# ============================================================================ activity.md
def test_published_activity_matches_the_change_log(env):
    s, i, hist, clock, _ = env
    s.section_set(T1, C, "intent", "summary", "Draft.", None)
    s.section_set(T1, C, "intent", "why", "Five days.", None)
    i.ask(T1, C, [{"title": "Who?", "body": "b", "kind": "free_text", "sections": []}])
    s.section_set(USER, C, "intent", "why", "Five long days.", hash_of(s, "why"))
    i.answer(USER, C, "Q-1", {"text": "The lead."}, i.questions(C)["Q-1"]["hash"])
    s.section_set(T2, C, "intent", "summary", "Draft, better.", hash_of(s, "summary"))
    hist.undo_change(USER, C, s.history(C, limit=1)[0]["id"])
    md = hist.activity_md(C, "intent")
    assert md.startswith("# Activity — Intent, version 1\n")
    assert "· Agent · Summary written · Why written" in md
    assert "· sam · Why edited" in md and "· sam · Q-1 answered" in md
    assert "· sam · undid the agent's change to Summary" in md
    assert "Totals: 4 changes by the agent, 3 changes by sam, 1 undo." in md
    # every change on the stage's documents and questions is counted
    counted = [r for r in s.history(C, limit=10_000)
               if r["actor"]["kind"] != "system" and r["kind"] not in ("activity", "doc_created")]
    assert len(counted) == 7
    # published and sent back: the next version counts from there
    s.set_stage(C, "intent", state="awaiting_signoff", published_rev=s._rev(C))
    s.set_stage(C, "intent", state="drafting", reason="Too vague.")
    clock.t += 86_400
    s.section_set(T1, C, "intent", "summary", "Sharper.", hash_of(s, "summary"))
    md = hist.activity_md(C, "intent")
    assert md.startswith("# Activity — Intent, version 2\n\nSince version 1 (published ")
    assert 'sent back: "Too vague.")' in md and "Totals: 1 change by the agent." in md


# ================================================================================= the API
def test_the_browser_api(env):
    s, i, hist, *_ = env

    def api(write: bool = False):
        def deco(fn):
            async def endpoint(request):
                try:
                    data = await (fn(request, await request.json()) if write else fn(request))
                except DraftError as e:
                    return JSONResponse(e.to_dict(), status_code=STATUS.get(e.code, 400))
                return JSONResponse(data)
            return endpoint
        return deco
    s.section_set(T1, C, "intent", "why", "Five days.", None)
    app = Starlette(routes=drafting_routes(s, api, i, history=hist))
    base = f"/api/changes/{C}/drafts"
    who = {"approver": "sam", "client_id": "tab-1"}
    with TestClient(app) as c:
        g = c.get(f"{base}/history/groups?doc=intent").json()["groups"]
        rid = g[0]["records"][0]["id"]
        assert c.post(f"{base}/undo/change/{rid}", json=who).json()["ok"]
        r = c.post(f"{base}/undo/change/{rid}", json=who)
        assert r.status_code == 409 and r.json()["error"]["code"] == "undo_stale"
        assert c.post(f"{base}/undo/turn/t1", json=who).status_code == 409
        assert c.get(f"{base}/turns/t1/summary").json()["headline"] == "Agent changed 1 document"
        assert c.get(f"{base}/turns/nope/summary").status_code == 404
        v = s._rev(C)
        s.section_set(T1, C, "intent", "why", "Six days.", None)
        assert c.post(f"{base}/docs/intent/sections/why/restore", json=who | {"rev": v}).json()["ok"]
        assert content(s, "why") == ""
        assert c.get(f"{base}/seen?viewer=sam").json() == {"bookmarks": {}, "unread": []}  # theirs
        assert c.post(f"{base}/seen", json=who | {"doc": "intent", "rev": s._rev(C)}).json()[
            "seen_rev"] == s._rev(C)
        s.section_set(T1, C, "intent", "why", "Seven days.", None)
        hl = c.get(f"{base}/docs/intent/highlights?viewer=sam").json()
        assert hl["sections"][0]["key"] == "why"
        assert c.get("/api/drafts?viewer=sam").json()["drafts"][0]["unread"] == 1
        assert c.post(f"{base}/seen", json=who | {"doc": "intent", "rev": -1}).status_code == 400
        assert json.loads(json.dumps(c.get(f"{base}/history?doc=intent").json()))["changes"]


# ============================================================================== backlinks
def test_backlinks_are_computed_from_the_references(env):
    s, *_ = env
    for k, v in SECTIONS.items():
        s.section_set(T1, C, "intent", k, v, None)
    s.open_stage(C, "requirements", "intake")
    s.set_stage(C, "intent", state="accepted")
    s.block_add(INTAKE, C, "requirements", "Close in three days",
                {"statement": "Month-end takes three days.", "from": "- O-1\n- S-2", "priority": "Must"})
    s.block_add(INTAKE, C, "requirements", "Route no-PO invoices",
                {"statement": "Routed the same day.", "from": "- O-1", "priority": "Must"})
    s.section_set(INTAKE, C, "requirements", "deferred", "- S-3 — later", None)
    got = s.backlinks(C, "intent")
    assert [b["label"] for b in got["O-1"]] == ["REQ-1", "REQ-2"]
    assert got["O-1"][0] == {"doc": "requirements", "section": "REQ-1.from", "target": "REQ-1",
                             "label": "REQ-1"}
    assert got["S-3"][0]["label"] == "Requirements › Deferred" and "O-2" not in got
    s.add_doc(C, "specs/REQ-1", "spec", "REQ-1 — Close in three days")
    assert s.backlinks(C, "requirements")["REQ-1"] == [
        {"doc": "specs/REQ-1", "section": None, "target": None, "label": "Delta spec"}]
