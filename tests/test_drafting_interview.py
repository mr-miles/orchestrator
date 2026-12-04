"""The Interview (docs/drafting-workspace 08): asking, answering, links, the play-back, the
renderers and the wake scheduler."""
from __future__ import annotations

import json
import re
import sqlite3
import threading

import pytest
from drafting_fixtures import ASSETS, INTENT, REG
from test_drafting_store import AGENT, USER, C, Clock, err, sections_of

from legion_orch.drafting import Actor, DraftStore, Interview, WakeScheduler
from legion_orch.drafting.interview import render_decisions_md, render_interview_json, render_questions_md
from legion_orch.workflow.guards import intake as intake_guards


@pytest.fixture
def iv(tmp_path):
    clock = Clock()
    s = DraftStore(sqlite3.connect(tmp_path / "s.db", check_same_thread=False), threading.RLock(),
                   REG, clock=clock)
    s.create_workspace(C)
    s.open_stage(C, "intent", "explore")
    return s, Interview(s), clock


def q(title="Who closes the month?", **kw) -> dict:
    return {"title": title, "body": "Plain words.", "kind": "single_choice",
            "options": [{"value": "lead", "label": "The ops lead"},
                        {"value": "clerk", "label": "A clerk"}], "allow_other": True,
            "sections": [{"doc": "intent", "section": "who"}]} | kw


def h(i: Interview, qid: str) -> str:
    return i.questions(C)[qid]["hash"]


def playback() -> dict:
    return {"title": "Is this the intent?", "body": "Here's the intent: …", "kind": "confirm",
            "raised_by": {"kind": "explorer", "ref": "playback"}}


# ------------------------------------------------------------------------------- asking
def test_ask_assigns_ids_and_validates(iv):
    s, i, _ = iv
    out = i.ask(AGENT, C, [q(), q("Is PDF reading part of this?", kind="confirm", options=None,
                                  recommendation={"answer": {"value": "no"}, "why": "You said so."})])
    assert out["ids"] == ["Q-1", "Q-2"]
    got = i.questions(C)["Q-1"]
    assert got["status"] == "open" and got["stage"] == "intent" and got["raised_by"] == {
        "kind": "explorer"} and got["sections"][0]["incorporated"] is False
    assert err(i.ask, AGENT, C, [q()] * 6).code == "too_many"
    assert err(i.ask, AGENT, C, [q(kind="poem")]).code == "invalid"
    assert err(i.ask, AGENT, C, [q(depends_on=["Q-9"])]).code == "invalid"
    assert err(i.ask, AGENT, C, [q(recommendation={"answer": {"value": "boss"}, "why": "x"})]
               ).code == "invalid"
    assert err(i.ask, AGENT, C, [q(sections=[{"doc": "intent", "section": "nope"}])]
               ).code == "unknown_section"
    assert err(i.ask, AGENT, C, [q(answer={"value": {"value": "lead"}})]).code == "invalid"
    assert err(i.ask, USER, C, [q()]).code == "agent_only"
    assert err(i.ask, AGENT, C, [q(stage="spec")]).code == "stage_readonly"
    # ids are never reused: a withdrawn question keeps its id
    i.withdraw(AGENT, C, "Q-1", "No longer matters.")
    assert i.ask(AGENT, C, [q()])["ids"] == ["Q-3"]
    assert i.questions(C)["Q-1"]["status"] == "withdrawn"


def test_dependencies_are_context_without_cycles(iv):
    s, i, _ = iv
    i.ask(AGENT, C, [q()])
    i.ask(AGENT, C, [q("Follow-up", depends_on=["Q-1"])])
    with pytest.raises(Exception) as e:
        i.revise(AGENT, C, "Q-1", {"depends_on": ["Q-2"]})
    assert "itself" in str(e.value)


def test_playback_rules(iv):
    s, i, _ = iv
    assert err(i.ask, AGENT, C, [playback() | {"recommendation": {"answer": {"value": "yes"},
                                                                   "why": "x"}}]).code == "invalid"
    assert err(i.ask, AGENT, C, [playback() | {"sections": [{"doc": "intent", "section": "who"}]}]
               ).code == "invalid"
    i.ask(AGENT, C, [playback()])
    assert err(i.ask, AGENT, C, [playback()]).code == "invalid"     # one open play-back


def test_revise_only_while_open(iv):
    s, i, _ = iv
    i.ask(AGENT, C, [q()])
    old = h(i, "Q-1")
    i.not_sure(USER, C, "Q-1", old)
    assert i.questions(C)["Q-1"]["not_sure"] is True
    out = i.revise(AGENT, C, "Q-1", {"title": "Who runs month-end?", "recommendation": None})
    assert out["hash"] == h(i, "Q-1") and i.questions(C)["Q-1"]["not_sure"] is False
    i.answer(USER, C, "Q-1", {"value": "lead"}, h(i, "Q-1"))
    assert err(i.revise, AGENT, C, "Q-1", {"title": "x"}).code == "question_settled"
    assert err(i.revise, AGENT, C, "Q-1", {"status": "open"}).code == "question_settled"
    assert err(i.revise, AGENT, C, "Q-9", {"title": "x"}).code == "unknown_question"


# ----------------------------------------------------------------------------- answering
def test_answers_carry_the_hash_they_saw(iv):
    s, i, _ = iv
    i.ask(AGENT, C, [q(recommendation={"answer": {"value": "lead"}, "why": "You said so."})])
    drawn = h(i, "Q-1")
    i.revise(AGENT, C, "Q-1", {"recommendation": {"answer": {"value": "clerk"}, "why": "x"}})
    e = err(i.agree, USER, C, "Q-1", drawn)
    assert e.code == "conflict" and e.data["question"]["recommendation"]["answer"] == {"value": "clerk"}
    assert err(i.answer, USER, C, "Q-1", {"value": "lead"}, drawn).code == "conflict"
    i.agree(USER, C, "Q-1", h(i, "Q-1"), note="mostly")
    a = i.questions(C)["Q-1"]["answer"]
    assert a["agreed_with_recommendation"] is True and a["value"] == {"value": "clerk", "note": "mostly"}
    assert a["by"] == "user:sam"


@pytest.mark.parametrize("question,answer,ok", [
    (q(), {"value": "lead"}, True),
    (q(), {"value": "boss"}, False),
    (q(), {"value": "other", "other_text": "The controller"}, True),
    (q(), {"value": "other"}, False),
    (q(), {"value": "lead", "other_text": "x"}, False),
    (q(), {"value": "lead", "note": "and sometimes a clerk"}, True),
    (q(kind="multi_choice"), {"values": ["lead", "clerk"]}, True),
    (q(kind="multi_choice"), {"values": []}, False),
    (q(kind="confirm", options=None), {"value": "yes"}, True),
    (q(kind="confirm", options=None), {"value": "maybe"}, False),
    (q(kind="free_text", options=None), {"text": "In my words"}, True),
    (q(kind="free_text", options=None), {"text": "  "}, False),
    (q(kind="form", options=None, fields=[{"key": "now", "label": "Days now", "kind": "number",
                                            "required": True}]), {"fields": {"now": 5}}, True),
    (q(kind="form", options=None, fields=[{"key": "now", "label": "Days now", "kind": "number",
                                            "required": True}]), {"fields": {"now": "five"}}, False),
    (q(kind="form", options=None, fields=[{"key": "now", "label": "Days now", "kind": "number",
                                            "required": True}]), {"fields": {}}, False),
])
def test_answer_values_fit_the_kind(iv, question, answer, ok):
    s, i, _ = iv
    i.ask(AGENT, C, [{k: v for k, v in question.items() if v is not None}])
    if ok:
        i.answer(USER, C, "Q-1", answer, h(i, "Q-1"))
        assert i.questions(C)["Q-1"]["status"] == "settled"
    else:
        assert err(i.answer, USER, C, "Q-1", answer, h(i, "Q-1")).code == "invalid"


def test_agree_all_takes_exactly_the_listed_questions(iv):
    s, i, _ = iv
    rec = {"recommendation": {"answer": {"value": "lead"}, "why": "You said so."}}
    i.ask(AGENT, C, [q(**rec), q("Second", **rec), q("No recommendation")])
    out = i.agree_all(USER, C, {"Q-1": h(i, "Q-1"), "Q-2": h(i, "Q-2")})
    assert out["agreed"] == ["Q-1", "Q-2"]
    qs = i.questions(C)
    assert all(qs[x]["answer"]["agreed_with_recommendation"] for x in ("Q-1", "Q-2"))
    assert qs["Q-3"]["status"] == "open"
    assert err(i.agree_all, USER, C, {"Q-3": h(i, "Q-3")}).code == "not_agreeable"
    i.ask(AGENT, C, [playback()])
    assert err(i.agree_all, USER, C, {"Q-4": h(i, "Q-4")}).code == "not_agreeable"
    assert err(i.agree, USER, C, "Q-3", h(i, "Q-3")).code == "no_recommendation"


def test_out_of_scope_only_unlinked(iv):
    s, i, _ = iv
    i.ask(AGENT, C, [q(), q("Unlinked", sections=[])])
    assert err(i.out_of_scope, USER, C, "Q-1", h(i, "Q-1")).code == "linked"
    i.out_of_scope(USER, C, "Q-2", h(i, "Q-2"), note="not now")
    assert i.questions(C)["Q-2"]["status"] == "out_of_scope"
    assert err(i.answer, Actor.agent("explorer", "explore"), C, "Q-1", {"value": "lead"},
               h(i, "Q-1")).code == "user_only"


# ------------------------------------------------------------------- links and sections
def test_links_hold_sections_open_until_worked_in(iv):
    s, i, _ = iv
    s.section_set(AGENT, C, "intent", "who", "- The ops lead", None)
    i.ask(AGENT, C, [q()])
    status = lambda: {x["key"]: x["status"] for x in s.read(C, "intent", ["who"])["sections"]}["who"]
    assert status() == "open" and s.read(C, "intent", ["who"])["sections"][0]["linked_questions"] == ["Q-1"]
    i.answer(USER, C, "Q-1", {"value": "lead"}, h(i, "Q-1"))
    assert status() == "open"
    assert err(i.incorporated, AGENT, C, "Q-1", [{"doc": "intent", "section": "why"}]).code == "invalid"
    i.incorporated(AGENT, C, "Q-1", [{"doc": "intent", "section": "who"}])
    assert status() == "done"
    # a changed answer must be worked in again
    i.answer(USER, C, "Q-1", {"value": "clerk"}, h(i, "Q-1"))
    assert status() == "open"
    i.link(AGENT, C, "Q-1", [{"doc": "intent", "section": "who"}], unlink=True)
    assert status() == "done"


def test_confirmed_by_needs_a_linked_yes(iv):
    s, i, _ = iv
    s.lock_acquire(USER, C, "intent", "outcomes")
    out = s.section_set(USER, C, "intent", "outcomes", "- Theirs\n- Also", None)
    s.lock_release(USER, C, "intent", "outcomes")
    hh = out["hashes"]["outcomes"]
    i.ask(AGENT, C, [q("Should O-2 go?", kind="confirm", options=None,
                       sections=[{"doc": "intent", "section": "outcomes"}])])
    assert err(s.section_set, AGENT, C, "intent", "outcomes", "- **O-1** Theirs", hh,
               confirmed_by="Q-1").code == "needs_user_confirmation"
    i.answer(USER, C, "Q-1", {"value": "no"}, h(i, "Q-1"))
    assert err(s.section_set, AGENT, C, "intent", "outcomes", "- **O-1** Theirs", hh,
               confirmed_by="Q-1").code == "needs_user_confirmation"
    i.answer(USER, C, "Q-1", {"value": "yes"}, h(i, "Q-1"))
    s.section_set(AGENT, C, "intent", "outcomes", "- **O-1** Theirs", hh, confirmed_by="Q-1")


# ----------------------------------------------------------------- the stage, play-back
def test_every_question_settled_and_the_playback_agreed_before_finalise(iv):
    s, i, _ = iv
    for k, v in sections_of(INTENT).items():
        s.section_set(AGENT, C, "intent", k, v, None)
    codes = lambda: [x["code"] for x in s.stage_check(C, "intent")["issues"]]
    assert codes() == ["playback_missing"]
    i.ask(AGENT, C, [q("Unlinked", sections=[])])
    assert "open_question" in codes()
    i.out_of_scope(USER, C, "Q-1", h(i, "Q-1"))
    i.ask(AGENT, C, [playback()])
    assert codes() == ["playback_missing"]
    i.answer(USER, C, "Q-2", {"value": "no", "note": "S-2 is wrong"}, h(i, "Q-2"))
    assert codes() == ["playback_missing"]
    i.ask(AGENT, C, [playback()])
    i.answer(USER, C, "Q-3", {"value": "yes"}, h(i, "Q-3"))
    assert s.stage_check(C, "intent")["complete"] is True


def test_a_section_change_makes_the_playback_stale(iv):
    s, i, _ = iv
    s.section_set(AGENT, C, "intent", "why", "Because.", None)
    i.ask(AGENT, C, [playback()])
    s.section_edit(USER, C, "intent", "why", [{"find": "Because", "replace": "Because of month-end"}])
    pb = i.questions(C)["Q-1"]
    assert pb["status"] == "withdrawn" and "changed" in pb["note"]
    i.ask(AGENT, C, [playback()])
    i.answer(USER, C, "Q-2", {"value": "yes"}, h(i, "Q-2"))
    s.section_edit(AGENT, C, "intent", "why", [{"find": "Because", "replace": "So"}])
    assert i.questions(C)["Q-2"]["status"] == "withdrawn"
    assert s.history(C, doc="interview")[0]["kind"] == "playback_invalidated"
    # notes and the interview itself don't count
    i.ask(AGENT, C, [playback()])
    s.notes_append(AGENT, C, "- a fact")
    i.ask(AGENT, C, [q("Another", sections=[])])
    assert i.questions(C)["Q-3"]["status"] == "open"


def test_answered_since_lists_the_person_s_answers(iv):
    s, i, _ = iv
    i.ask(AGENT, C, [q(), q("Second", sections=[])])
    rev = s._rev(C)
    i.answer(USER, C, "Q-1", {"value": "lead"}, h(i, "Q-1"))
    i.not_sure(USER, C, "Q-2", h(i, "Q-2"), note="need to ask finance")
    got = i.answered_since(C, rev)
    assert got == [{"id": "Q-1", "kind": "answered", "value": {"value": "lead"},
                    "agreed_with_recommendation": False, "changed": False},
                   {"id": "Q-2", "kind": "not_sure", "note": "need to ask finance"}]


def test_interview_appears_in_the_overview_and_takes_comments(iv):
    s, i, _ = iv
    i.ask(AGENT, C, [q()])
    docs = {d["doc"]: d for d in s.overview(C)["documents"]}
    assert docs["interview"]["progress"] == 0.0
    th = s.comment_start(USER, C, "interview", "Q-1", "What's an ops lead?")
    assert th["thread"]["section"] == "Q-1"
    assert err(s.section_set, AGENT, C, "interview", "Q-1", "{}", None).code == "use_question_tools"


# ---------------------------------------------------------------------------- renderers
def test_renderers(iv):
    s, i, _ = iv
    i.ask(AGENT, C, [q(), q("Unlinked", sections=[], kind="free_text", options=None)])
    i.answer(USER, C, "Q-1", {"value": "other", "other_text": "The controller", "note": "monthly"},
             h(i, "Q-1"))
    i.out_of_scope(USER, C, "Q-2", h(i, "Q-2"), note="later")
    qs = i.questions(C)
    md = render_questions_md(qs.values())
    assert "- [x] Q-1: Who closes the month? — The controller (monthly)" in md
    assert "- [x] Q-2: Unlinked — out of scope (later)" in md
    assert ASSETS.validate("questions", md) == []
    assert not re.search(r"^\s*[-*]\s*\[ \]", md, re.M)          # G-I3 holds
    assert intake_guards is not None
    assert ASSETS.validate("questions", render_questions_md([])) == []
    dec = render_decisions_md("intent", qs.values())
    assert "**Who closes the month?** The controller (monthly)" in dec and "Q-2" not in dec
    # cross-stage dependencies are copied under 'referenced'
    s.open_stage(C, "requirements", "intake")
    i.ask(Actor.agent("intake", "intake"), C, [q("Which first?", sections=[], depends_on=["Q-1"])])
    out = json.loads(render_interview_json(C, "requirements", i.questions(C)))
    assert [x["id"] for x in out["questions"]] == ["Q-3"]
    assert [x["id"] for x in out["referenced"]] == ["Q-1"]
    assert REG.validate_data("interview", out) == []


# ------------------------------------------------------------------------ the scheduler
class Mono:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_answers_are_debounced_with_a_maximum_wait():
    t = Mono()
    w = WakeScheduler(t)
    assert w.event(C, "intent", "answer", "Q-1") == []
    t.t = 29
    assert w.due() == [] and w.next_due() == 30
    t.t = 30
    [wake] = w.due()
    assert wake.reasons == ["answer Q-1"] and wake.summary() == "1 answer"
    # someone answering every 25 s still wakes the agent within 2 minutes of the first answer
    fired = []
    for n in range(10):
        t.t = 100 + 25 * n
        fired += w.event(C, "intent", "answer", f"Q-{n}") + w.due()
        if n == 4:
            assert w.next_due() == 220              # the cap, not 30 s after the last answer
    assert len(fired) == 1 and fired[0].summary() == "6 answers"   # at 225: no timer ran at 220


def test_immediate_triggers_take_the_waiting_answers():
    t = Mono()
    w = WakeScheduler(t)
    w.event(C, "intent", "answer", "Q-1")
    t.t = 5
    [wake] = w.event(C, "intent", "comment", "c-1")
    assert wake.reasons == ["answer Q-1", "comment: c-1"] and wake.summary() == "1 answer; comment: c-1"
    assert w.due() == [] and w.next_due() is None                  # the debounce was cancelled
    assert w.event(C, "intent", "leave") == []                    # nothing waiting: no wake
    w.event(C, "intent", "answer", "Q-2")
    assert [x.reasons for x in w.event(C, "intent", "leave")] == [["answer Q-2"]]
    assert w.event(C, "intent", "done_for_now")[0].reasons == ["done_for_now"]
    with pytest.raises(ValueError):
        w.event(C, "intent", "edit")


def test_triggers_during_a_turn_fire_once_when_it_ends():
    t = Mono()
    w = WakeScheduler(t)
    w.turn_started(C, "intent")
    assert w.event(C, "intent", "comment", "c-1") == []
    w.event(C, "intent", "answer", "Q-1")
    t.t = 500
    assert w.due() == [] and w.next_due() is None
    [wake] = w.turn_finished(C, "intent")
    assert wake.reasons == ["comment: c-1", "answer Q-1"]
    assert w.turn_finished(C, "intent") == []
    # stages are independent
    w.turn_started(C, "intent")
    assert len(w.event(C, "requirements", "feedback", "H-1")) == 1


# ------------------------------------------------------------------------------ publishing
def test_publish_render_files_hashes_and_guard(iv):
    from legion_orch.drafting.publish import check_render, publish_render, sha256
    s, i, _ = iv
    for k, v in sections_of(INTENT).items():
        s.section_set(AGENT, C, "intent", k, v, None)
    i.ask(AGENT, C, [playback()])
    i.answer(USER, C, "Q-1", {"value": "yes"}, h(i, "Q-1"))
    s.comment_start(USER, C, "intent", "why", "Is this right?", quote="month-end")
    assert err(publish_render, s, i, C, "intent").code == "not_publishing"
    s.set_stage(C, "intent", state="publishing")
    files = publish_render(s, i, C, "intent")["files"]
    paths = [f["path"] for f in files]
    assert paths[0] == "tickets/explore/intent.md" and "tickets/explore/questions.md" in paths
    assert {"tickets/explore/supporting/" + n for n in
            ("interview.json", "decisions.md", "comments.md", "notes.md", "activity.md")} <= set(paths)
    intent = files[0]["content"]
    assert REG.get("intent").rules.validate(intent, resolver=s.resolver(C)) == []
    assert "Is this right?" in next(f for f in files if f["path"].endswith("comments.md"))["content"]
    act = next(f for f in files if f["path"].endswith("activity.md"))["content"]
    assert "sam · Q-1 answered" in act and "Totals:" in act
    render = s._stage(C, "intent")["render"]
    attested = {f["path"]: sha256(f["content"]) for f in files}
    assert check_render(render, attested) == []
    attested["tickets/explore/intent.md"] = sha256(intent + "tampered")
    assert check_render(render, attested) == ["tickets/explore/intent.md differs from the draft "
                                              "that was finalised"]
    del attested["tickets/explore/questions.md"]
    assert len(check_render(render, attested)) == 2
    assert check_render(None, {}) != []


def test_feedback_goes_back_to_its_stage(iv):
    from legion_orch.drafting.feedback import Feedback, render_feedback_md
    s, i, _ = iv
    published = []
    fb = Feedback(s, publish=lambda c, p, content: published.append((p, content)))
    intake = Actor.agent("intake", "intake")
    md = render_feedback_md("intent", "intake", [{"text": "S-2 doesn't say who confirms.",
                                                  "refs": ["S-2"]}, {"text": "No measure for O-2.",
                                                                     "refs": ["O-2", "M-1"]}])
    assert REG.get("feedback").rules.validate(md) == []
    assert "(about M-1)" in md and "(about S-2)" not in md
    # only to an earlier, accepted stage
    s.open_stage(C, "requirements", "intake")
    assert err(fb.raise_, intake, C, "intent", [{"text": "x"}]).code == "invalid"   # not accepted
    s.set_stage(C, "intent", state="accepted")
    assert err(fb.raise_, intake, C, "requirements", [{"text": "x"}]).code == "invalid"
    assert err(fb.raise_, AGENT, C, "intent", [{"text": "x"}]).code == "agent_only"
    out = fb.raise_(intake, C, "intent", [{"text": "S-2 doesn't say who confirms.", "refs": ["S-2"]}])
    assert out["path"] == "tickets/intake/feedback/1.md" and published[0][0] == out["path"]
    # the intent's agent (after the reopen) deals with it; the stage can't finish until then
    s.set_stage(C, "intent", state="drafting", ticket_id="explore.2")
    issues = [x["code"] for x in s.stage_check(C, "intent")["issues"]]
    assert "feedback_open" in issues
    assert fb.list(C, "intent")[0]["points"][0]["refs"] == ["S-2"]
    assert err(fb.addressed, AGENT, C, out["path"], ["P-1"], "x").code == "stage_readonly"
    explorer2 = Actor.agent("explorer", "explore.2")
    assert err(fb.addressed, explorer2, C, out["path"], ["P-7"], "x").code == "invalid"
    fb.addressed(explorer2, C, out["path"], ["P-1"], "Asked in the Interview: Q-1")
    assert "feedback_open" not in [x["code"] for x in s.stage_check(C, "intent")["issues"]]
    assert fb.list(C, status="addressed")[0]["points"][0]["note"] == "Asked in the Interview: Q-1"
    # the controller records critic and sign-off feedback directly
    fb.received(C, "intent", "H-0", "tickets/explore.2/feedback/h0-1.md", [{"text": "Too vague."}])
    assert len(fb.list(C, "intent")) == 1


# ------------------------------------------------------------------- drafting turns (wiring)
class _FakeCtl:
    """What DraftingTurns needs: changes with drafting_turn, the drafts, spawn, stopping."""
    def __init__(self, store, results):
        import asyncio
        self.drafts, self.stopping, self.tasks = store, asyncio.Event(), []
        self.calls, self.results = [], list(results)
        ctl = self

        class CE:
            async def drafting_turn(self, stage, reasons):
                ctl.calls.append((stage, reasons))
                gate = ctl.results.pop(0)
                if callable(gate):
                    return await gate()
                return gate
        self.changes = {C: CE()}

    def spawn(self, coro):
        import asyncio
        t = asyncio.ensure_future(coro)
        self.tasks.append(t)
        return t


@pytest.mark.anyio
async def test_wakes_become_turns_and_seen_moves_only_when_a_turn_finishes(iv):
    import asyncio

    from legion_orch.drafting.turns import DraftingTurns
    s, i, _ = iv
    release = asyncio.Event()

    async def slow():
        await release.wait()
        return True
    ctl = _FakeCtl(s, [slow, True, False, True])
    t = DraftingTurns(ctl, clock=lambda: 0.0, retry_s=0)
    t.event(C, "intent", "stage_opened")                 # turn 1 starts (and waits)
    await asyncio.sleep(0)
    s.section_set(USER, C, "intent", "why", "Theirs.", None)
    t.event(C, "intent", "comment", "c-1")               # during the turn: joins the next
    t.event(C, "intent", "mode", "draft_first")
    assert ctl.calls == [("intent", "stage_opened")]
    release.set()
    for _ in range(20):
        await asyncio.sleep(0)
    assert ctl.calls[1] == ("intent", "comment: c-1; mode: draft_first")
    assert s._stage(C, "intent")["agent_seen_rev"] > 0
    seen = s._stage(C, "intent")["agent_seen_rev"]
    t.event(C, "intent", "done_for_now")                 # turn 3 fails: seen stays, one retry
    for _ in range(40):
        await asyncio.sleep(0)
    assert [c[1] for c in ctl.calls[2:]] == ["done_for_now", "retry"]
    assert t.turns[2][3] is False and t.turns[3][3] is True
    assert s._stage(C, "intent")["agent_seen_rev"] >= seen
    await asyncio.gather(*ctl.tasks)


@pytest.mark.anyio
async def test_nothing_to_do_is_not_retried_and_disabled_turns_drop_events(iv):
    import asyncio

    from legion_orch.drafting.turns import DraftingTurns
    s, i, _ = iv
    ctl = _FakeCtl(s, [None])
    t = DraftingTurns(ctl, clock=lambda: 0.0, retry_s=0)
    t.event(C, "intent", "comment", "c-1")
    for _ in range(10):
        await asyncio.sleep(0)
    assert len(ctl.calls) == 1 and t.turns[0][3] is None
    t.enabled = False
    t.event(C, "intent", "comment", "c-2")
    await asyncio.sleep(0)
    assert len(ctl.calls) == 1


def test_a_finding_that_names_a_tag_or_an_image_stays_text():
    """M7 (rota): the critic wrote ``<shift_id>``; G-W3 refused the feedback document as HTML,
    the planner never heard the critique and re-finalised the same spec."""
    from legion_orch.drafting.feedback import render_feedback_md
    md = render_feedback_md("spec", "critic", [
        {"text": "Route /shifts/<shift_id>/cancel closes every reminder; see ![x](y)."},
        {"text": "Keep `<shift_id>` and ``a ` <b>`` in code; 1 < 2 is fine."}])
    assert REG.get("feedback").rules.validate(md) == []
    assert "/shifts/\\<shift_id>/cancel" in md and "\\![x](y)" in md
    assert "`<shift_id>`" in md and "``a ` <b>``" in md and "1 < 2" in md
