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


# --------------------------------------------------------------------------- Reopen (03 § 6)
async def _intent_then_hold(f: Flow) -> None:
    """The intent signed; the requirements stage opened but left with the person."""
    f.auto_draft = False
    await f.explore()
    assert f.status("intake") == "drafting"


async def _resign_intent(f: Flow, ticket: str, why: str | None) -> None:
    """The reopened intent finalised again (``why``: a changed Why) and signed at H-0's copy."""
    from legion_orch.drafting import Actor
    agent, d, iv, cid = Actor.agent("explorer", ticket), f.ctl.drafts, f.ctl.interview, f.ce.cid
    if why:
        d.section_set(agent, cid, "intent", "why", why,
                      d.read(cid, "intent", ["why"])["sections"][0]["hash"])
    if "playback_missing" in [i["code"] for i in d.stage_check(cid, "intent")["issues"]]:
        [q] = iv.ask(agent, cid, [{"title": "Is this the intent?", "body": "…", "kind": "confirm",
                                   "raised_by": {"kind": "explorer", "ref": "playback"}}])["ids"]
        iv.answer(Actor.user("miles"), cid, q, {"value": "yes"}, iv.questions(cid)[q]["hash"])
    await f.ce.finalise_stage("intent")
    await f.settle()
    await f.publish(ticket, "intent", {"intent": f"tickets/{ticket}/intent.md"})
    signoff = next(c for c in f.ticket(ticket).criteria)
    await f.signoff(signoff)


@scenario(intent=False)
async def test_reopening_the_intent_freezes_the_later_stage_until_it_is_signed_again(f: Flow):
    await _intent_then_hold(f)
    stage = lambda s: f.ctl.drafts._stage(f.ce.cid, s)              # noqa: E731
    out = await f.ce.reopen_stage("intent", "S-2 is unclear")
    await f.settle()
    assert "explore.2" in out.note and f.status("explore.2") == "drafting"
    assert (stage("intent")["state"], stage("intent")["ticket_id"]) == ("drafting", "explore.2")
    assert stage("requirements")["state"] == "frozen" and stage("requirements")["needs_review"]
    from legion_orch.drafting import Actor, DraftError
    with pytest.raises(DraftError) as e:                       # the old ticket is superseded
        f.ctl.drafts.section_set(Actor.agent("explorer", "explore"), f.ce.cid, "intent", "why",
                                 "x", "y")
    assert e.value.code == "stale_ticket"
    assert f.ticket("explore.2").findings == ["S-2 is unclear"]
    await _resign_intent(f, "explore.2", "Nobody says hello today, and that hurts.")
    assert stage("intent")["state"] == "accepted"
    st = stage("requirements")                                  # intake was never passed:
    assert st["state"] == "drafting" and st["needs_review"]    # it goes on, to be reviewed
    assert f.status("intake") == "drafting" and "intake.2" not in f.ce.st.tickets


@scenario(intent=False)
async def test_reopening_a_signed_stage_redoes_what_consumed_it(f: Flow):
    await f.explore()
    await f.intake()
    f.auto_draft = False                                         # leave the spec with the person
    await f.signoff("H-1")                                       # requirements signed
    await f.ce.reopen_stage("intent")
    await f.settle()
    assert f.ctl.drafts._stage(f.ce.cid, "spec")["state"] == "frozen"
    await _resign_intent(f, "explore.2", "Nobody greets the user, which is rude.")
    # the intent changed: the stale rule redoes intake (a new instance, on its existing drafts)
    assert f.status("intake.2") == "drafting"
    st = f.ctl.drafts._stage(f.ce.cid, "requirements")
    assert (st["state"], st["ticket_id"], st["needs_review"]) == ("drafting", "intake.2", True)
    assert f.ctl.drafts._doc(f.ce.cid, "requirements")["blocks"][0]["id"] == "REQ-1"


@scenario(intent=False)
async def test_feedback_from_intake_reopens_the_intent(f: Flow):
    from legion_orch.drafting import Actor
    await _intent_then_hold(f)
    out = f.ctl.feedback.raise_(Actor.agent("intake", "intake"), f.ce.cid, "intent",
                                [{"text": "S-1 doesn't say who runs the program.", "refs": ["S-1"]}])
    await f.settle()
    doc = f.ce.docs.read(f"changes/{f.ce.cid}/{out['path']}")
    assert doc.schema == "feedback" and "S-1" in doc.content
    assert f.status("explore.2") == "drafting"
    assert f.ctl.drafts._stage(f.ce.cid, "requirements")["state"] == "frozen"
    assert [x["code"] for x in f.ctl.drafts.stage_check(f.ce.cid, "intent")["issues"]] == [
        "feedback_open"]


@scenario()
async def test_reopen_is_refused_once_delivery_has_started(f: Flow):
    from legion_orch.drafting import DraftError
    await f.to_build()
    with pytest.raises(DraftError) as e:
        await f.ce.reopen_stage("intent")
    assert e.value.code == "delivery_started"
    with pytest.raises(DraftError):
        await f.ce.reopen_stage("spec")                 # not accepted? or delivery: refused


@scenario(intent=False)
async def test_drafts_raise_attention_items(f: Flow):
    from legion_orch.drafting import Actor
    agent, cid = Actor.agent("explorer", "explore"), f.ce.cid
    titles = lambda: [i.title for i in f.ce.attention_items if i.kind == "draft"]  # noqa: E731
    f.ctl.interview.ask(agent, cid, [{"title": "Who?", "body": "b", "kind": "free_text",
                                      "sections": []}])
    async with f.ce.lock:
        f.ce.save()
    assert titles() == ["1 question waiting for you (intent)"]
    th = f.ctl.drafts.comment_start(Actor.user("miles", "t"), cid, "intent", "why", "Why?")
    f.ctl.drafts.comment_reply(agent, cid, th["thread"]["thread"], "Because.")
    await f.draft_intent()                   # (answers its own play-back; Q-1 still open)
    async with f.ce.lock:
        f.ce.save()
    assert "The agent replied to your comment" in titles()
    q = f.ctl.interview.questions(cid)["Q-1"]
    f.ctl.interview.answer(Actor.user("miles"), cid, "Q-1", {"text": "Me."}, q["hash"])
    async with f.ce.lock:
        f.ce.save()
    assert "Ready to finalise (intent)" in titles()
    assert all(i.blocking for i in f.ce.attention_items if i.title.startswith("Ready"))


@scenario(intent=False)
async def test_finalise_is_refused_while_the_stages_ticket_is_not_drafting(f: Flow):
    """M7 (invoice): the publish run reported BLOCKED, the drafts read 'drafting' and Finalise
    answered 500. It is refused as read-only, and the drafts are left as they were."""
    await f.draft_intent()
    await f.ce.finalise_stage("intent")
    await f.settle()
    f.ctl.drafts.set_stage(f.ce.cid, "intent", state="drafting")
    with pytest.raises(DraftError) as e:
        await f.ce.finalise_stage("intent")
    assert e.value.code == "stage_readonly" and "ticket is" in e.value.message
    assert f.ctl.drafts._stage(f.ce.cid, "intent")["state"] == "drafting"


@scenario(intent=False)
async def test_a_drafted_plan_whose_work_its_role_would_refuse_is_refused_while_drafting(f: Flow):
    """M7 (invoice, returns): the scaffold's work had no ``requirements``; Finalise let it
    through and the publish guard (G-P1) refused it with the stage frozen. Now the write is
    refused, so the planner fixes it while drafting."""
    from engine_harness import TASKS, plan_doc
    good = plan_doc(TASKS, ("verify", "can-merge"))
    assert f.ctl._draft_json_problems("tickets", good) == []
    bad = plan_doc(TASKS, ("verify", "can-merge"), scaffold={"goal": "set the project up"})
    problems = f.ctl._draft_json_problems("tickets", bad)
    assert problems and all(p.startswith("scaffold:") for p in problems)
    assert any("requirements" in p for p in problems)
    assert f.ctl._draft_json_problems("oracle", bad) == []
    assert f.ctl.drafts.json_extra == f.ctl._draft_json_problems
    # a plan drafted before the check: Finalise names it
    d, cid = f.ctl.drafts, f.ce.cid
    d.create_workspace(cid, "g")
    d.open_stage(cid, "spec", "design")
    planner = Actor.agent("planner", "design")
    with pytest.raises(DraftError, match="scaffold:"):               # refused while drafting
        d.section_set(planner, cid, "tickets", "content", json.dumps(bad), None)
    d.json_extra = None
    d.section_set(planner, cid, "tickets", "content", json.dumps(bad), None)
    d.json_extra = f.ctl._draft_json_problems
    issues = d.stage_check(cid, "spec")["issues"]
    assert any(i.get("doc") == "tickets" and "requirements" in i["message"] for i in issues), issues
