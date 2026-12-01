"""The intent stage in Legion's engine (docs/drafting-workspace 03, 06): the drafting hold,
Finalise, the publish run and its render guard (G-PR1), H-0 signed by the requester, stage
states following the ticket, and a rejection coming back as feedback."""
from __future__ import annotations

import json

import pytest
from engine_harness import Flow, scenario

from legion_orch.drafting import Actor, DraftError
from legion_orch.workflow.engine import WorkflowError


@scenario(intent=False)
async def test_the_intent_waits_with_the_user_and_finalise_starts_its_publish_run(f: Flow):
    x = f.ticket("explore")
    assert (x.status, x.attempt) == ("drafting", 0) and not f.runs("explore")
    stage = lambda: f.ctl.drafts._stage(f.ce.cid, "intent")
    assert (stage()["state"], stage()["ticket_id"]) == ("drafting", "explore")
    assert f.status("intake") == "pending"
    # an incomplete stage can't be finalised
    with pytest.raises(DraftError) as e:
        await f.ce.finalise_stage("intent")
    assert e.value.code == "stage_incomplete" and stage()["state"] == "drafting"
    await f.draft_intent()
    await f.ce.finalise_stage("intent")
    await f.settle()
    run = f.run("explore", "explorer")
    assert f.ticket("explore").attempt == 1 and stage()["state"] == "publishing"
    mcp = json.loads(f.runner.mcp_configs[-1])["mcpServers"]
    assert mcp["drafting"]["url"].endswith("/drafting/mcp") and "legion" in mcp
    # drafts are frozen while publishing
    agent = Actor.agent("explorer", "explore")
    with pytest.raises(DraftError, match="being published"):
        f.ctl.drafts.section_set(agent, f.ce.cid, "intent", "why", "late", "x")
    out = await f.publish("explore", "intent", {"intent": "tickets/explore/intent.md"})
    assert out.accepted, out
    assert stage()["state"] == "awaiting_signoff" and "H-0" in f.ce.signoffs_waiting()
    await f.signoff("H-0")
    assert stage()["state"] == "accepted" and f.status("intake") == "working"
    intent = f"file:changes/{f.ce.cid}/tickets/explore/intent.md@"
    assert f.ce.tickets.root.pointers["intent"].startswith(intent)
    assert run.id in f.ce.runs


@scenario(intent=False)
async def test_what_is_published_must_be_what_was_rendered(f: Flow):
    await f.draft_intent()
    await f.ce.finalise_stage("intent")
    await f.settle()
    out = await f.publish("explore", "intent", {"intent": "tickets/explore/intent.md"},
                          tamper="tickets/explore/supporting/notes.md", exit_agent=False)
    assert not out.accepted
    assert any("G-PR1" in v and "notes.md differs" in v for v in out.violations), out.violations


@scenario(intent=False)
async def test_a_rejected_intent_comes_back_with_the_reason_as_feedback(f: Flow):
    await f.draft_intent()
    await f.ce.finalise_stage("intent")
    await f.settle()
    await f.publish("explore", "intent", {"intent": "tickets/explore/intent.md"})
    await f.signoff("H-0", approve=False, reason="Who confirms a missing order is unclear.")
    x = f.ticket("explore")
    assert (x.status, x.attempt) == ("drafting", 0)              # back to the user, no attempt
    st = f.ctl.drafts._stage(f.ce.cid, "intent")
    assert st["state"] == "drafting"
    [fb] = f.ctl.feedback.list(f.ce.cid, "intent")
    assert fb["source"] == "H-0" and fb["points"][0]["text"].startswith("Who confirms")
    doc = f.ce.docs.read(f"changes/{f.ce.cid}/{fb['path']}")
    assert doc.schema == "feedback" and "Who confirms" in doc.content
    issues = [i["code"] for i in f.ctl.drafts.stage_check(f.ce.cid, "intent")["issues"]]
    assert issues == ["feedback_open"]         # the play-back stands until a section changes
    # the explorer deals with it; the person agrees a new play-back; it goes round again
    agent = Actor.agent("explorer", "explore")
    f.ctl.feedback.addressed(agent, f.ce.cid, fb["path"], ["P-1"], "Who now names the budget holder.")
    who = f.ctl.drafts.read(f.ce.cid, "intent", ["who"])["sections"][0]["hash"]
    f.ctl.drafts.section_set(agent, f.ce.cid, "intent", "who",
                             "- The user: is greeted\n- Budget holders: confirm", who)
    assert "playback_missing" in [i["code"] for i in f.ctl.drafts.stage_check(
        f.ce.cid, "intent")["issues"]]               # that edit made the play-back stale
    iv = f.ctl.interview
    [q] = iv.ask(agent, f.ce.cid, [{"title": "Is this the intent?", "body": "…", "kind": "confirm",
                                     "raised_by": {"kind": "explorer", "ref": "playback"}}])["ids"]
    iv.answer(Actor.user("miles"), f.ce.cid, q, {"value": "yes"}, iv.questions(f.ce.cid)[q]["hash"])
    await f.ce.finalise_stage("intent")
    await f.settle()
    assert f.ticket("explore").attempt == 1
    await f.publish("explore", "intent", {"intent": "tickets/explore/intent.md"})
    await f.signoff("H-0")
    assert f.status("intake") == "working"


@scenario(intent=False, requester="sam")
async def test_h0_is_signed_by_the_requester(f: Flow):
    assert f.ce.change.requester == "sam"
    await f.draft_intent()
    await f.ce.finalise_stage("intent")
    await f.settle()
    await f.publish("explore", "intent", {"intent": "tickets/explore/intent.md"})
    with pytest.raises(WorkflowError, match="requester"):
        await f.signoff("H-0", approver="miles")               # a decision owner, but not theirs
    await f.signoff("H-0", approver="sam")
    assert f.status("intake") == "working"
    await f.intake()
    with pytest.raises(WorkflowError, match="not a decision owner"):
        await f.signoff("H-1", approver="sam")                 # H-1 stays the owners'
