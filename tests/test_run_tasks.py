"""A run is the orchestrator's A2A task in the agent's one inbox (services/agents/tasks.py): an
accepted ``report`` records the work and ends the task with it (DONE completes it, BLOCKED asks
back); ``a2a_reply`` on it gives up, and the orchestrator asks again when a turn ends with no
accepted report."""
from __future__ import annotations

import asyncio

import httpx
from engine_harness import Flow, scenario
from test_a2a import V, client, rpc, send, task_when, to_critique, token

from legion_orch.identity import WorkloadBinding
from legion_orch.server import A2AHub
from legion_orch.workflow.model import R_FAILED, R_REPORTED


async def intake_report(f: Flow, run, **kw):
    atts = await f.published(run.ticket, "requirements")
    req, risk = atts[f"tickets/{run.ticket}/requirements.md"], atts[f"tickets/{run.ticket}/risk.json"]
    outputs = {} if kw.get("status") == "BLOCKED" else {"requirements": req, "risk": risk}
    return await f.report(run, list(atts.values()), exit_agent=False, outputs=outputs, **kw)


@scenario()
async def test_the_assignment_is_the_tasks_first_message_and_the_prompt_says_where(f: Flow):
    run = f.run("intake")
    prompt = f.runner.payloads[run.sandbox]["prompt.md"]
    assert "inbox()" in prompt and run.id in prompt and "report(" in prompt
    view = f.ce.task_view(run)
    assert view["task_id"] == run.id and view["from"] == "orchestrator"
    assert view["state"] == "working" and view["messages"][0]["text"] == run.instructions
    assert "intake" in run.instructions and len(run.instructions) > len(prompt)


@scenario()
async def test_an_accepted_report_ends_the_task(f: Flow):
    run = f.run("intake")
    out = await f.reply(run, "completed")                      # nothing reported yet
    assert not out["ok"] and "no accepted report" in out["message"] and run.attempts == 1
    assert f.ce.task_view(run)["state"] == "working"
    await intake_report(f, run, status="DONE")
    assert f.ce.task_view(run)["state"] == "completed"         # the report ended it
    assert (await f.reply(run, "completed"))["note"] == "the task was ended already"
    assert f.status("intake") == "working"                      # its turn has not ended yet
    await f.exit_agent(run)
    assert run.concluded and f.status("intake") == "checking"   # on to its sign-off


@scenario()
async def test_a_blocked_report_asks_back_and_escalates(f: Flow):
    run = f.run("intake")
    await intake_report(f, run, status="BLOCKED", blocked_reason="the goal is ambiguous",
                        missing_decision="greet in which language?")
    assert f.ce.task_view(run)["state"] == "input-required"
    await f.exit_agent(run)
    assert (f.status("intake"), f.ticket("intake").waiting) == ("waiting", "blocked")


@scenario()
async def test_failed_gives_up_and_the_run_fails(f: Flow):
    run = f.run("intake")
    out = await f.reply(run, "failed", "I cannot read the repository")
    assert out["ok"] and run.status == R_FAILED
    assert "gave up" in run.failure.reason and "cannot read" in run.failure.reason
    await f.settle()
    t = f.ticket("intake")                 # an attempt of its: the next round starts
    assert (t.status, t.attempt) == ("working", 2) and f.run("intake").id != run.id


@scenario()
async def test_the_agent_keeps_its_mcp_access_until_its_turn_ends(f: Flow):
    """After its accepted report it may still answer what waits in its inbox; once its turn has
    ended (the run concluded) its token is useless."""
    run = f.run("intake")
    b = WorkloadBinding(sandbox=run.sandbox_ref, change=f.ce.cid, task=run.ticket, role=run.role)
    tok = f.ctl.auth.identity.tokens.issue(b, "spiffe://t/x")
    await intake_report(f, run, status="DONE")
    assert run.status == R_REPORTED and f.ctl.run_for_bearer(tok) is not None
    await f.exit_agent(run)
    assert f.ctl.run_for_bearer(tok) is None


@scenario()
async def test_the_report_says_what_waits_in_the_inbox(f: Flow):
    """A message that arrived during the work: the accepted report's answer counts it, and the
    agent answers it before it ends its turn (what is left gets a turn of its own after)."""
    planner, critic = await to_critique(f)
    async with client(f) as c:
        await rpc(c, "critic@critique", send("Is REQ-1 final?"), token(f, planner))
        for _ in range(100):
            if A2AHub.of(f.ctl).inbox.pending(f.ce.cid, "critic@critique"):
                break
            await asyncio.sleep(0.02)
    doc = await f.write(critic, "critique.md", "critique PASS")
    design = f.ticket("design")
    plan = [x for v in design.outputs.values() for x in (v if isinstance(v, list) else [v])]
    out = await f.ce.handle_report(critic.id, "DONE", "ok", plan + [doc],
                                   {"verdict": "PASS", "findings": [], "checked": ["x"]},
                                   None, None, False, {"critique": doc})
    assert out.accepted and "inbox" in out.instruction
    assert len(A2AHub.of(f.ctl).inbox.pending(f.ce.cid, "critic@critique")) == 1


@scenario()
async def test_a_peer_can_ask_back_or_decline(f: Flow):
    planner, critic = await to_critique(f)
    async with client(f) as c:
        for state, expect in (("input-required", "TASK_STATE_INPUT_REQUIRED"),
                              ("rejected", "TASK_STATE_REJECTED")):
            res = await rpc(c, "critic@critique", send(f"question ({state})"), token(f, planner))
            tid = res["task"]["id"]
            for _ in range(100):
                if A2AHub.of(f.ctl).inbox.pending(f.ce.cid, "critic@critique"):
                    break
                await asyncio.sleep(0.02)
            hub = A2AHub.of(f.ctl)
            assert (await hub.agent_reply(f.ce, critic, tid, "which REQ do you mean?", state))["ok"]
            t = await task_when(c, "critic@critique", tid, token(f, planner),
                                done=(expect,))
            assert t["status"]["state"] == expect
            assert "which REQ" in str(t["status"]["message"])
    assert httpx and V                                          # (helpers shared with test_a2a)


@scenario()
async def test_a_question_back_is_in_the_senders_inbox_and_its_reply_continues_the_task(f: Flow):
    """critic@critique answers the planner's message with a question (input-required): the planner
    sees it in its inbox, and its reply is the next message on the same task."""
    planner, critic = await to_critique(f)
    async with client(f) as c:
        res = await rpc(c, "critic@critique", send("Is REQ-1 final?"), token(f, planner))
        tid = res["task"]["id"]
        for _ in range(100):
            if A2AHub.of(f.ctl).inbox.pending(f.ce.cid, "critic@critique"):
                break
            await asyncio.sleep(0.02)
        assert (await A2AHub.of(f.ctl).agent_reply(f.ce, critic, tid, "Final as of which spec version?",
                                     "input-required"))["ok"]
        await task_when(c, "critic@critique", tid, token(f, planner),
                        done=("TASK_STATE_INPUT_REQUIRED",))
        [q] = A2AHub.of(f.ctl).inbox.questions_for(f.ce.cid, "planner@design")
        assert (q.task_id, q.card) == (tid, "critic@critique") and q.view()["kind"] == "question"
        hub = A2AHub.of(f.ctl)
        out = await hub.agent_reply(f.ce, planner, tid, "Version 2.", "completed")   # its answer
        assert out["ok"] and out["state"].startswith("sent")
        for _ in range(100):
            if A2AHub.of(f.ctl).inbox.pending(f.ce.cid, "critic@critique"):
                break
            await asyncio.sleep(0.02)
        [item] = A2AHub.of(f.ctl).inbox.pending(f.ce.cid, "critic@critique")
        assert item.task_id == tid and item.text == "Version 2."     # the same conversation
        assert not A2AHub.of(f.ctl).inbox.questions_for(f.ce.cid, "planner@design")
        assert (await A2AHub.of(f.ctl).agent_reply(f.ce, critic, tid, "Then yes, final.", "completed"))["ok"]
        t = await task_when(c, "critic@critique", tid, token(f, planner))
        assert t["status"]["state"] == "TASK_STATE_COMPLETED"


@scenario()
async def test_a_turn_that_ends_with_the_task_open_is_followed_by_another_and_both_are_recorded(f: Flow):
    import json
    run = f.run("intake")
    with open(f.ce.run_dir(run.id) / "agent.log", "a") as fh:      # it ends its turn, no report
        fh.write(json.dumps({"type": "result", "subtype": "success", "result": "done?"}) + "\n")
    await f.exit_agent(run)
    first, second = run.turns                                       # the runner asked again
    assert (first.n, first.exit_code, first.asked) == (1, 0, None) and first.ended_at
    assert second.n == 2 and second.asked and second.exit_code is None
    await intake_report(f, run, status="DONE")               # it ends the task
    await f.exit_agent(run)
    assert f.status("intake") == "checking" and run.turns[-1].exit_code == 0
    turns = f.ce.json_doc(f"control/runs/{run.id}/outcome.json")["turns"]
    assert [t["n"] for t in turns] == [1, 2] and turns[1]["asked"] == second.asked
