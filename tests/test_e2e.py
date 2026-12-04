"""End-to-end: real HTTP server (MCP + git smart-HTTP + API), LocalRunner, scripted agents."""
import asyncio
import dataclasses
import json
import socket
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

import httpx
import pytest

from legion_orch.config import load_config
from legion_orch.identity import WorkloadBinding
from legion_orch.server import build_servers
from legion_orch.server.views import change_state
from legion_orch.workflow.engine import Controller, WorkflowError

ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _make_repo(path: Path) -> None:
    path.mkdir()
    run = lambda *a: subprocess.run(["git", *a], cwd=path, check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@t")
    run("config", "user.name", "t")
    (path / "src").mkdir()
    (path / "src" / "greet.txt").write_text("hi\n")
    (path / "README.md").write_text("demo\n")
    run("add", "-A")
    run("commit", "-q", "-m", "init")


async def _wait(engine, pred, what, timeout=90):
    for _ in range(int(timeout / 0.2)):
        if pred():
            return
        stuck = {k: (t.waiting, [(r.id, r.failure.reason[:300] if r.failure else r.status)
                                for r in engine.runs.values() if r.ticket == k])
                 for k, t in engine.st.tickets.items()
                 if t.status == "waiting"} if hasattr(engine, "st") else {}
        if stuck:
            raise AssertionError(f"waiting for {what}, but tickets wait on a human: {stuck}")
        await asyncio.sleep(0.2)
    states = {k: t.status for k, t in engine.st.tickets.items()} if hasattr(engine, "st") else {}
    extra = ""
    if hasattr(engine, "st"):
        d = engine.st.tickets.get("design")
        extra = (f"; design attempt {d.attempt} findings {d.findings}" if d else "") + "; events: " + \
            " | ".join(e["message"][:200] for e in engine.timeline_events()[-8:])
    raise AssertionError(f"timeout waiting for {what}; tickets={states}{extra}")


def _config(tmp_path, port):
    cfg_path = tmp_path / "orchestrator.yaml"
    fake = tmp_path / "claude"       # stands in for the agent CLI, whatever flags it is given
    fake.write_text(f"#!/bin/sh\nexec {sys.executable} {ROOT / 'tests/fake_agent.py'}\n")
    fake.chmod(0o755)
    cfg_path.write_text(textwrap.dedent(f"""
        project: e2e
        workspaces: [{{name: app, source: {tmp_path / 'src-repo'}, base_branch: main}}]
        decision_owners: [miles, ana]
        state_dir: state
        assets_dir: {ROOT / 'assets'}
        workflow_doc: {ROOT / 'WORKFLOW.md'}
        server: {{host: 127.0.0.1, port: {port}, agent_host: 127.0.0.1, public_host: 127.0.0.1,
                  mcp_port: {_free_port()}, git_port: {_free_port()}, token_port: {_free_port()},
                  a2a_port: {_free_port()}}}
        limits: {{max_parallel: 4, run_timeout_s: 120}}
        retrospective: {{auto: false}}    # the scripted agents play no retrospective
        sandbox:
          runner: local
          templates_dir: {ROOT / 'policies'}
          agent_bin: "{fake}"
    """))
    return load_config(cfg_path)


def test_full_workflow(tmp_path):
    asyncio.run(_full_workflow(tmp_path))


def test_r3_governance(tmp_path):
    asyncio.run(_r3_workflow(tmp_path))


async def _full_workflow(tmp_path):
    _make_repo(tmp_path / "src-repo")
    port = _free_port()
    cfg = _config(tmp_path, port)
    ctl = Controller(cfg)
    servers = await build_servers(ctl, log_level="warning")
    task = asyncio.gather(*(srv.serve() for srv in servers))
    server = servers[0]
    try:
        await _wait(ctl, lambda: server.started, "server start", 20)
        # two changes share one controller / state_dir and run concurrently
        a = await ctl.start_change("Say hello and goodbye", "app")
        b = await ctl.start_change("Say hello and goodbye, again", "app", requester="sam")
        assert a.cid != b.cid
        await asyncio.gather(_drive(a, ctl, port), _drive(b, ctl, port, requester="sam"))
        await _event_streams(ctl, cfg, a)
        old_token = ctl.auth.identity.tokens.issue(
            WorkloadBinding(sandbox="s", change=a.cid, task="intake", role="intake"), "x")
        await _identity_checks(ctl, cfg)
    finally:
        for srv in servers:
            srv.should_exit = True
        await task

    # nothing transient survives: no payloads with tokens, no sandboxes
    leftovers = [p for p in cfg.state_dir.rglob("*") if p.name in ("run.env", "mcp.json")]
    assert leftovers == [], leftovers

    # restart: everything is rebuilt from the tables and the document store
    ctl2 = Controller(cfg)
    ctl2.load()
    assert set(ctl2.changes) == {a.cid, b.cid}
    for old in (a, b):
        new = ctl2.changes[old.cid]
        assert new.change.status == "READY"
        assert new.change.model_dump() == old.change.model_dump()      # typed records round-trip
        json.dumps(change_state(ctl2, new))                             # the UI state serialises
        assert list(new.st.tickets) == list(old.st.tickets)
        assert {k: t.status for k, t in new.st.tickets.items()} == \
            {k: t.status for k, t in old.st.tickets.items()}
        assert {k: r.status for k, r in new.runs.items()} == {k: r.status for k, r in old.runs.items()}
        assert any(m.path.endswith("/log") for m in ctl2.docs.list(f"changes/{old.cid}/control/runs/")), \
            "agent logs archived in store"
        assert any(k.startswith("ticket:") for k in ctl2.svc.journal.fold(old.cid))   # its history
    assert ctl2.auth.identity.tokens.verify(old_token) is None     # signing key never persisted
    assert all(r.sandbox_ref for _, r in ctl2.all_runs())


async def _signoff(ce, tid: str, approver: str = "miles", timeout: float = 90) -> None:
    await _wait(ce, lambda: tid in ce.signoffs_waiting(), tid, timeout)
    await ce.human_action(tid, "approve", approver)


INTENT = {"summary": "Greet the user and say goodbye.", "why": "The app says nothing today.",
          "who": "- The user: is greeted", "outcomes": "- The user is greeted and sent off.",
          "scenarios": "- When the app runs, it says hello, then goodbye.",
          "in_scope": "- Two greetings", "out_of_scope": "- Translations",
          "success_measures": "- Running it prints both lines."}


async def _intent(ce, ctl, port: int, requester: str | None) -> None:
    """The intent stage: drafted in the workspace (the agent's tools and the person's answer,
    in process), finalised through the operator API, published by the explorer's run (the
    fake agent, over /drafting/mcp and /mcp), signed at H-0 by the requester."""
    from legion_orch.drafting import Actor
    await _wait(ce, lambda: ce.st.tickets["explore"].status == "drafting", "the intent stage")
    agent, d = Actor.agent("explorer", "explore"), ctl.drafts
    # the stage opening woke the explorer: a drafting turn (a consult run, both MCP servers)
    notes = lambda: d.read(ce.cid, "notes")["sections"][0]["content"]     # noqa: E731
    await _wait(ce, lambda: "turn for intent: stage_opened" in notes(), "the first drafting turn", 60)
    turn = next(r for r in ce.runs.values() if r.ticket == "explore" and r.drafting)
    await _wait(ce, lambda: turn.status != "ACTIVE", "the first drafting turn's end", 60)
    assert turn.consult and turn.status == "ACCEPTED" and not ce.st.tickets["explore"].attempt
    for key, content in INTENT.items():
        d.section_set(agent, ce.cid, "intent", key, content, None)
    [q] = ctl.interview.ask(agent, ce.cid, [{
        "title": "Is this the intent?", "body": "…", "kind": "confirm",
        "raised_by": {"kind": "explorer", "ref": "playback"}}])["ids"]
    ctl.interview.answer(Actor.user(requester or "miles"), ce.cid, q, {"value": "yes"},
                         ctl.interview.questions(ce.cid)[q]["hash"])
    base = f"http://127.0.0.1:{port}/api/changes/{ce.cid}/drafts"
    async with httpx.AsyncClient() as c:
        r = await c.post(f"{base}/stages/intent/finalise", json={"approver": requester or "miles"})
        assert r.status_code == 200, r.text
    await _wait(ce, lambda: "H-0" in ce.signoffs_waiting(), "H-0", 90)
    assert d.read(ce.cid, "intent")["sections"][0]["content"] == INTENT["summary"]
    assert ctl.drafts._stage(ce.cid, "intent")["state"] == "awaiting_signoff"
    if requester:
        with pytest.raises(WorkflowError, match="requester"):
            await ce.human_action("H-0", "approve", "miles")
    await ce.human_action("H-0", "approve", requester or "miles")
    await _wait(ce, lambda: ctl.drafts._stage(ce.cid, "intent")["state"] == "accepted", "accepted")


def _put(d, cid, agent, doc, key, content) -> None:
    cur = d.read(cid, doc, [key])["sections"][0]
    if cur["content"] != content:
        d.section_set(agent, cid, doc, key, content, cur["hash"] or None)


async def _finalised(ce, ctl, port: int, stage: str, ticket: str, role: str, draft) -> None:
    """A drafted stage, as the person and the drafting agent leave it: ``draft(drafts, agent)``
    written, any feedback dealt with, a play-back agreed; then Finalise through the API."""
    from legion_orch.drafting import Actor
    await _wait(ce, lambda: ce.st.tickets[ticket].status == "drafting", f"the {stage} stage")
    d, iv, agent = ctl.drafts, ctl.interview, Actor.agent(role, ticket)
    draft(d, agent)
    # feedback (a critique's) can land just after the ticket is back in drafting: deal with
    # whatever is open, and again if Finalise names more
    for _ in range(20):
        for f in ctl.feedback.list(ce.cid, stage):
            ctl.feedback.addressed(agent, ce.cid, f["path"], [p["id"] for p in f["points"]],
                                   "Revised.")
        if "playback_missing" in [i["code"] for i in d.stage_check(ce.cid, stage)["issues"]]:
            [q] = iv.ask(agent, ce.cid, [{"title": f"Is this the {stage}?", "body": "…",
                                          "kind": "confirm",
                                          "raised_by": {"kind": role, "ref": "playback"}}])["ids"]
            iv.answer(Actor.user("miles"), ce.cid, q, {"value": "yes"},
                      iv.questions(ce.cid)[q]["hash"])
        async with httpx.AsyncClient() as c:
            r = await c.post(f"http://127.0.0.1:{port}/api/changes/{ce.cid}/drafts/stages/{stage}/finalise",
                             json={"approver": "miles"})
        if r.status_code == 200 or "feedback_open" not in r.text:
            break
        await asyncio.sleep(0.25)
    assert r.status_code == 200, r.text


def _requirements(ce):
    """Two requirements citing the whole intent, and the risk (R3: pretend secrets)."""
    def draft(d, agent):
        if not d._doc(ce.cid, "requirements")["blocks"]:
            cite = "\n".join(f"- {i}" for i in d.resolver(ce.cid).document("intent").ids(
                ["outcomes", "scenarios", "in_scope"]))
            for text in ("greet.txt says hello", "bye.txt says goodbye"):
                d.block_add(agent, ce.cid, "requirements", text,
                            {"statement": text, "from": cite, "priority": "Must"})
        signals = [{"name": n, "score": 0, "rationale": "not affected"} for n in (
            "security", "authorization", "data_migration", "external_side_effect", "ui",
            "performance", "infrastructure", "irreversible_action", "novelty_uncertainty",
            "verification_quality")]
        signals += [{"name": "public_api", "score": 2, "rationale": "files are the public API"},
                    {"name": "scope_breadth", "score": 1, "rationale": "two files"}]
        if "R3" in ce.change.goal:
            signals = [x for x in signals if x["name"] != "security"] + [
                {"name": "security", "score": 3, "rationale": "pretend secrets are involved"}]
        _put(d, ce.cid, agent, "risk", "content", json.dumps({"signals": signals}))
    return draft


def _spec(ce, overview: str):
    """The spec overview (``overview``), the two delta specs and the plan's JSON documents."""
    def draft(d, agent):
        for key, content in {"overview": overview, "file_placement": "- src/greet.txt\n- src/bye.txt",
                             "flow": "Each file holds its greeting.",
                             "compatibility": "Nothing existing changes.",
                             "failure_modes": "- A file is missing: its check fails."}.items():
            _put(d, ce.cid, agent, "spec", key, content)
        for req in ("REQ-1", "REQ-2"):
            for key, content in {"current": "Nothing greets.", "change": "Add the file.",
                                 "contracts": "```text\nsrc/*.txt: one line\n```",
                                 "acceptance": "- Given the repo, when checked, then it holds."}.items():
                _put(d, ce.cid, agent, f"specs/{req}", key, content)
        _put(d, ce.cid, agent, "oracle", "content", json.dumps({
            "acceptance_tests": ["tests/acceptance/test_greet.sh"],
            "acceptance_commands": ["sh tests/acceptance/test_greet.sh"],
            "integration_commands": ["test -f docs/README.md"],
            "criteria": [{"id": "AC-1", "requirement": "REQ-1", "text": "hello"},
                         {"id": "AC-2", "requirement": "REQ-2", "text": "goodbye"}],
            "surfaces": [{"id": "files", "description": "the repository files are the interface",
                          "commands": ["test -f README.md"], "pins": ["README.md"]}]}))
        _put(d, ce.cid, agent, "environment", "content", json.dumps({
            "summary": "the default image", "profiles": {"default": {"tools": []}}, "roles": {},
            "rationale": "no environment stage"}))
        r3 = ce.change.tier == "R3"
        crit = ["verify", "review", *(["security", "architecture"] if r3 else []), "can-merge"]
        kinds = {"verify": "controller:verify", "review": "agent:reviewer",
                 "security": "agent:security", "architecture": "agent:architecture",
                 "can-merge": "controller:can-merge"}

        def build(tid, title, soul, reqs, files, verification, group, join=False):
            return {"into": "builds", "group": group, "join": join, "ticket": {
                "id": tid, "type": "agent:implementer", "goal": title, "inputs": ["spec", "specs"],
                "work": {"soul": soul, "requirements": reqs, "files_modified": files,
                         "instructions": title, "acceptance": [title], "verification": verification},
                "criteria": [{"id": f"{c}:{tid}", "type": kinds[c]} for c in crit]}}
        _put(d, ce.cid, agent, "tickets", "content", json.dumps({"add": [
            build("T1", "write hello", "backend-engineer", ["REQ-1"], ["src/greet.txt"],
                  ["grep -q hello src/greet.txt"], 0),
            build("T2", "write goodbye", "senior-developer", ["REQ-2"], ["src/bye.txt"],
                  ["grep -q goodbye src/bye.txt"], 0, join=True),
            build("T3", "document", "senior-developer", ["REQ-1"], ["docs/"],
                  ["test -f docs/README.md"], 1)],
            "cancel": ["scaffold"]}))                      # the repository has its tooling
    return draft


async def _to_h1_and_spec(ce, ctl, port) -> None:
    """Requirements drafted, finalised, published, signed (H-1); the spec drafted twice – the
    critique sends the first back as feedback – up to H-E1."""
    await _finalised(ce, ctl, port, "requirements", "intake", "intake", _requirements(ce))
    await _signoff(ce, "H-1")
    await _wait(ce, lambda: ce.change.tier is not None, "the tier, from the signed risk")
    await _finalised(ce, ctl, port, "spec", "design", "planner", _spec(ce, "Write the files."))
    await _finalised(ce, ctl, port, "spec", "design", "planner",
                     _spec(ce, "Write greet and bye files, and their docs."))
    assert [f["source"] for f in ctl.feedback.list(ce.cid, "spec", status=None)] == ["critic"]
    assert ce.st.tickets["design"].attempt == 1         # rework went to the person: no attempt
    await _wait(ce, lambda: "H-E1" in ce.signoffs_waiting(), "H-E1", 90)


async def _drive(ce, ctl=None, port=None, requester=None):
    t = ce.st.tickets
    if ctl is not None:
        await _intent(ce, ctl, port, requester)
        await _to_h1_and_spec(ce, ctl, port)
    assert ce.change.tier == "R2"               # public_api=2 floor
    with pytest.raises(WorkflowError, match="not a decision owner"):
        await ce.human_action("H-E1", "approve", "mallory")
    await ce.human_action("H-E1", "approve", "miles")
    await _wait(ce, lambda: {"T1", "T2", "T3", "integration"} <= set(t), "the plan's tickets")
    await _signoff(ce, "H-2", "ana")            # R2: the oracle, signed off
    await _signoff(ce, "H-3", timeout=150)
    await _wait(ce, lambda: ce.change.status == "READY", "publication")
    assert t["T1"].attempt == 2                 # review FAIL -> rework
    assert t["T2"].attempt == 2                 # verification FAIL -> rework
    # T3's out-of-scope change never left its sandbox: the hub refused the push (G-B3 at push,
    # checked by the agent), so its one report was in scope
    t3_runs = [ce.runs[r] for r in t["T3"].runs]
    assert not any(v.startswith("G-B3") for r in t3_runs for vs in r.violations for v in vs)
    assert all(x.status == "passed" for x in t.values() if x.id != "scaffold"
               and x.parent != "scaffold") and t["scaffold"].status == "cancelled"

    # every run's sandbox is gone; documents are namespaced, versioned & immutable
    await _wait(ce, lambda: all(r.sandbox_deleted for r in ce.runs.values()
                                if r.status == "ACCEPTED"), "sandbox cleanup", 20)
    sb_root = ce.cfg.state_dir / "local-sandboxes"
    names = {r.sandbox for r in ce.runs.values() if r.sandbox}
    mine = [p for p in sb_root.glob("lg-*") if p.name in names] if sb_root.exists() else []
    assert mine == [], mine
    assert ce.docs.latest_version(f"changes/{ce.cid}/tickets/design/spec.md") == 2
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        ce.docs.conn.execute("UPDATE documents SET content='x'")

    # the change's integration branch holds all its work
    head = ce.tickets.t["change"].sha
    show = lambda p: subprocess.run(["git", "show", f"{head}:{p}"], cwd=ce.git.repo,
                                    capture_output=True, text=True).stdout
    assert show("src/greet.txt") == "hello\n\n"
    assert show("src/bye.txt") == "goodbye\n"
    assert "goodbye" in show("docs/README.md")
    assert "grep -q hello" in show("tests/acceptance/test_greet.sh")      # the oracle's


async def _r3_workflow(tmp_path):
    _make_repo(tmp_path / "src-repo")
    port = _free_port()
    cfg = _config(tmp_path, port)
    ctl = Controller(cfg)
    servers = await build_servers(ctl, log_level="warning")
    task = asyncio.gather(*(srv.serve() for srv in servers))
    server = servers[0]
    try:
        await _wait(ctl, lambda: server.started, "server start", 20)
        ce = await ctl.start_change("R3: say hello and goodbye", "app")
        t = ce.st.tickets
        await _intent(ce, ctl, port, None)
        await _to_h1_and_spec(ce, ctl, port)
        assert ce.change.tier == "R3" and "baseline" in t and "H-2b" in t
        await _signoff(ce, "H-E1")
        await _signoff(ce, "H-2")
        await _signoff(ce, "H-2b")                  # R3: the baseline, signed off on its own
        await _wait(ce, lambda: t["baseline"].status == "passed", "the baseline")
        await _signoff(ce, "H-3", timeout=150)
        await _wait(ce, lambda: ce.change.status == "READY", "publication")
        assert {"security:T1", "architecture:T1"} <= set(t)     # the plan's R3 judges
        assert all(t[x].status == "passed" for x in ("security:T1", "architecture:T1"))
    finally:
        for srv in servers:
            srv.should_exit = True
        await task


async def _sse(c, url: str):
    """The (event, data) pairs of a server-sent event stream, as they arrive."""
    async with c.stream("GET", url) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        name = None
        async for line in r.aiter_lines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                yield name, json.loads(line[6:])


async def _event_streams(ctl, cfg, ce):
    """The UI's streams: the change list, the attention items and a change's state on connect,
    then only when they change; a finished run's log, then its end."""
    import httpx
    base = f"http://127.0.0.1:{cfg.server.port}/api"
    async with httpx.AsyncClient(timeout=10) as c:
        stream = _sse(c, f"{base}/changes/{ce.cid}/events")
        first = [await anext(stream), await anext(stream), await anext(stream)]
        assert [n for n, _ in first] == ["changes", "attention", "state"]
        assert {x["id"] for x in first[0][1]} == set(ctl.changes)
        assert set(first[1][1]) == {"needs_you", "inbox"}
        assert {i["change"] for i in first[1][1]["inbox"]} <= set(ctl.changes)
        assert first[2][1]["change"]["id"] == ce.cid and "version" not in first[2][1]
        ce.event("note", "an event alone changes nothing the UI shows")      # bumps the version
        async with ce.lock:                                    # a real change of the state
            ce.change.goal = "say hello and goodbye, said again"
            ce.save()
        name, state = await asyncio.wait_for(anext(stream), 5)      # only the real change arrives
        while name != "state":                                     # (its list changed too)
            name, state = await asyncio.wait_for(anext(stream), 5)
        assert state["change"]["goal"] == "say hello and goodbye, said again"
        await stream.aclose()
        run = next(iter(ce.runs.values()))
        log = [x async for x in _sse(c, f"{base}/runs/{run.id}/log/events")]
        assert [n for n, _ in log] == ["log", "end"]
        assert log[0][1]["from"] == 0 and log[0][1]["entries"] and not log[0][1]["live"]
        bad = await c.get(f"{base}/changes/nope/events")
        assert bad.status_code == 400
        stream = _sse(c, f"{base}/events")                     # pages without a change: no state
        first = [await anext(stream), await anext(stream)]
        assert [n for n, _ in first] == ["changes", "attention"]
        assert {x["workspace"] for x in first[0][1]} == {cfg.workspaces[0].name}
        await stream.aclose()


async def _identity_checks(ctl, cfg):
    """The token endpoint and MCP refuse anything but a managed sandbox's valid JWT-SVID."""
    import httpx

    from legion_orch.identity import JWT_SPIFFE
    from legion_orch.workflow.engine import VerifierGrant
    token_url, git = cfg.server.token_url, cfg.server.git_base_url
    operator = f"http://127.0.0.1:{cfg.server.port}"
    ic = cfg.identity
    form = lambda svid, **kw: {"grant_type": "client_credentials", "client_assertion_type": JWT_SPIFFE,
                               "client_assertion": svid, "audience": ic.token_audience,
                               "scope": ic.scope} | kw
    async with httpx.AsyncClient() as c:
        # each listener serves only its own purpose: no git or token endpoint on the operator port,
        # no operator API on the agent-facing ports
        assert (await c.post(f"{operator}/oauth/token")).status_code == 404
        assert (await c.get(f"{operator}/git/app.git/info/refs")).status_code == 404
        for base in (git, token_url):
            assert (await c.get(base.rsplit("/", 1)[0] + "/api/changes")).status_code == 404
        ui = await c.get(f"{operator}/")
        csp = ui.headers["content-security-policy"]
        assert "script-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
        assert "<script>" not in ui.text and " onclick=" not in ui.text
        unknown = ctl.auth.dev_spire.mint("not-a-managed-sandbox", ic.svid_audience)
        r = await c.post(token_url, data=form(unknown))
        assert r.status_code == 401 and r.json()["error"] == "invalid_client"
        deleted = next(r.sandbox_ref for _, r in ctl.all_runs())
        r = await c.post(token_url, data=form(ctl.auth.dev_spire.mint(deleted, ic.svid_audience)))
        assert r.status_code == 401                               # deleted sandboxes get nothing
        known = "lg-test-verifier"
        real = next(iter(ctl.changes))       # a verifier reaches its own change's hub only
        ctl.auth.register_verifier(known, VerifierGrant(id="verifier:test", change=real,
                                                        task="build:T1"))
        r = await c.post(token_url, data=form(ctl.auth.dev_spire.mint(known, "wrong-aud")))
        assert r.status_code == 401
        from legion_orch.identity import DevSpire
        forged = DevSpire(ic.trust_prefix, kid=ctl.auth.dev_spire.kid).mint(known, ic.svid_audience)
        r = await c.post(token_url, data=form(forged))
        assert r.status_code == 401                               # signed by the wrong key
        r = await c.post(token_url, data=form(ctl.auth.dev_spire.mint(known, ic.svid_audience)))
        assert r.status_code == 200 and r.json()["token_type"] == "Bearer"
        tok = r.json()["access_token"]
        # valid identity but no live run (all runs finished) -> MCP refuses, with a visible reason
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "get_assignment", "arguments": {}}}
        hdr = {"Accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}
        for h in ({}, {"Authorization": f"Bearer {tok}"}):
            res = (await c.post(cfg.server.mcp_url, json=body, headers=hdr | h)).json()["result"]
            assert res["isError"] and "no live run" in res["content"][0]["text"]
        auth = {"Authorization": f"Bearer {tok}"}
        r = await c.get(f"{git}/app.git/info/refs?service=git-upload-pack", headers=auth)
        assert r.status_code == 200                               # verifier: read-only fetch
        r = await c.get(f"{git}/other.git/info/refs?service=git-upload-pack", headers=auth)
        assert r.status_code == 404                               # ...of its own hub only
        r = await c.get(f"{git}/app.git/info/refs?service=git-receive-pack", headers=auth)
        assert r.status_code == 403                               # ...but never push
        ctl.auth.unregister_verifier(known)
        r = await c.get(f"{git}/app.git/info/refs?service=git-upload-pack", headers=auth)
        assert r.status_code == 401                               # grant ends with the sandbox

    # task-scoped: a token only works for the live run of the task (and role) it names
    from legion_orch.workflow.model import Run
    ce = next(iter(ctl.changes.values()))
    ce.runs["r9999"] = Run(id="r9999", ticket="T1", role="implementer", soul="s", attempt=9,
                           status="ACTIVE", sandbox="lg-x", sandbox_ref="lg-x")
    try:
        good = WorkloadBinding(sandbox="lg-x", change=ce.cid, task="T1", role="implementer")
        assert ctl.run_for_bearer(ctl.auth.identity.tokens.issue(good, "x"))[1].id == "r9999"
        for wrong in ({"task": "T2"}, {"role": "reviewer"}, {"change": "c-other"},
                      {"sandbox": "lg-y"}):
            bad = dataclasses.replace(good, **wrong)
            assert ctl.run_for_bearer(ctl.auth.identity.tokens.issue(bad, "x")) is None, wrong
        assert ctl.auth.sandbox_binding("lg-x") == good
    finally:
        del ce.runs["r9999"]


@pytest.mark.anyio
async def test_operator_api_errors(tmp_path):
    """Writes need the operator token; malformed input is a 400, never a 500."""
    import httpx

    from legion_orch.server.web import build_app
    _make_repo(tmp_path / "src-repo")
    cfg = _config(tmp_path, _free_port())
    cfg.server.operator_token = "op-secret"
    app = build_app(Controller(cfg))          # no lifespan: the controller is not started

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://op") as c:
        assert (await c.get("/api/changes")).json() == []
        r = await c.post("/api/changes", json={"goal": "x"})
        assert r.status_code == 403
        tok = {"X-Operator-Token": "op-secret"}
        r = await c.post("/api/changes", content=b"{not json", headers=tok)
        assert r.status_code == 400 and "JSON" in r.json()["error"]
        r = await c.post("/api/changes", json=["a"], headers=tok)
        assert r.status_code == 400
        r = await c.post("/api/changes/nope/action", json={"action": "attest"}, headers=tok)
        assert r.status_code == 400 and "unknown change" in r.json()["error"]
        assert (await c.get("/api/doc")).status_code == 400
        assert (await c.get("/api/doc?path=nope.md")).status_code == 404
        assert (await c.get("/api/doc?path=x&version=abc")).status_code == 400


@pytest.mark.anyio
async def test_the_built_ui_is_served(tmp_path, monkeypatch):
    """The bundle bun builds into static/dist: index without caching, hashed assets cached for
    good, nothing outside dist; without a build, a page that says how to make one."""
    import httpx

    from legion_orch.server import web
    _make_repo(tmp_path / "src-repo")
    app = web.build_app(Controller(_config(tmp_path, _free_port())))
    dist = tmp_path / "dist"
    monkeypatch.setattr(web, "UI_DIST", dist)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://op") as c:
        r = await c.get("/")
        assert r.status_code == 503 and "bun run build" in r.text
        assert "script-src 'self'" in r.headers["content-security-policy"]
        (dist / "assets").mkdir(parents=True)
        (dist / "index.html").write_text('<script type="module" src="/assets/index-1.js">'
                                         "</script>")
        (dist / "assets/index-1.js").write_text("export {}")
        (dist / "favicon.svg").write_text("<svg/>")
        (tmp_path / "secret.txt").write_text("no")
        r = await c.get("/")
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
        r = await c.get("/assets/index-1.js")
        assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
        assert r.headers["content-type"].startswith("text/javascript")
        assert (await c.get("/favicon.svg")).status_code == 200
        for bad in ("/../secret.txt", "/assets/../../secret.txt", "/%2e%2e/secret.txt",
                    "/index.html", "/assets/missing.js"):
            assert (await c.get(bad)).status_code == 404, bad
        assert (await c.get("/api/changes")).json() == []      # the API still comes first


def test_serve_stops_on_ctrl_c_with_a_ui_stream_open(tmp_path):
    """One Ctrl+C stops every listener, even with the UI's event stream connected (uvicorn's own
    per-server signal handlers left all but one listener running and waited on the stream)."""
    import signal
    import subprocess
    import time

    import httpx
    _make_repo(tmp_path / "src-repo")
    port = _free_port()
    _config(tmp_path, port)
    proc = subprocess.Popen([sys.executable, "-m", "legion_orch.cli", "-c",
                             str(tmp_path / "orchestrator.yaml"), "serve"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/api/meta", timeout=1)
                break
            except httpx.TransportError:
                time.sleep(0.1)
        cid = httpx.post(f"http://127.0.0.1:{port}/api/changes", json={"goal": "stream", "workspace": "app"},
                         timeout=10).json()["change"]
        with httpx.stream("GET", f"http://127.0.0.1:{port}/api/changes/{cid}/events", timeout=10) as s:
            next(s.iter_lines())                          # the stream is live
            proc.send_signal(signal.SIGINT)
            start = time.monotonic()
            assert proc.wait(timeout=8) == 0, proc.stdout.read()
            assert time.monotonic() - start < 4           # did not sit out the graceful timeout
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()


@pytest.mark.anyio
async def test_document_listing_hides_controller_records_unless_asked(tmp_path):
    import httpx
    from engine_harness import Flow

    from legion_orch.server.web import build_app

    f = await Flow.create(tmp_path)
    await f.intake()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=build_app(f.ctl)),
                                 base_url="http://op") as c:
        prefix = f"changes/{f.ce.cid}/"
        default = [d["path"] for d in (await c.get(f"/api/docs?prefix={prefix}")).json()]
        every = [d["path"] for d in (await c.get(f"/api/docs?prefix={prefix}&all=1")).json()]
    mine = [p for p in default if p.startswith(prefix + "tickets/intake/")]
    assert {prefix + "tickets/intake/requirements.md", prefix + "tickets/intake/risk.json",
            prefix + "tickets/intake/questions.md"} <= set(mine)              # as rendered
    assert prefix + "tickets/explore/intent.md" in default      # the intent, as published
    assert prefix + "tickets/H-0/signoff.json" in default
    control = set(every) - set(default)
    assert prefix + "control/goal.md" in control           # the records are the journal's
    assert any("/control/runs/" in p for p in control)    # runs are audit documents
    assert not any(p.endswith(("/control/change.json", "/control/workflow.json"))
                   for p in control)
    await f.stop()


@pytest.mark.anyio
async def test_mcp_server_offers_tools_only(tmp_path):
    """The SDK's MCPServer always advertises prompts and resources (python-sdk #2473), so
    clients call methods the gateway policy denies. Over HTTP, on both handshakes (initialize
    for 2025 revisions, server/discover for 2026-07-28), only tools are advertised, and
    prompts/resources methods are unknown."""
    import httpx
    import uvicorn
    from engine_harness import Flow
    from mcp import Client, MCPError

    from legion_orch.server import MCP_TOOLS
    from legion_orch.server.web import build_mcp_app

    f = await Flow.create(tmp_path)
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(await build_mcp_app(f.ctl), host="127.0.0.1",
                                        port=port, log_level="warning"))
    task = asyncio.create_task(srv.serve())
    while not srv.started:
        await asyncio.sleep(0.02)
    url = f"http://127.0.0.1:{port}/mcp"
    hdr = {"Accept": "application/json, text/event-stream"}
    try:
        async with httpx.AsyncClient() as c:
            init = await c.post(url, headers=hdr, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-11-25", "capabilities": {},
                    "clientInfo": {"name": "t", "version": "1"}}})
            assert set(init.json()["result"]["capabilities"]) == {"tools"}
            for method in ("resources/list", "resources/read", "prompts/list"):
                r = await c.post(url, headers=hdr | {"Mcp-Protocol-Version": "2025-11-25"},
                                 json={"jsonrpc": "2.0", "id": 2, "method": method, "params": {}})
                assert r.json()["error"]["code"] == -32601, method
        async with Client(url) as cl:
            assert cl.protocol_version == "2026-07-28"          # server/discover handshake
            caps = cl.server_capabilities.model_dump(exclude_none=True)
            assert set(caps) == {"tools"}, caps
            with pytest.raises(MCPError, match="Method not found"):
                await cl.list_resources()
            assert {t.name for t in (await cl.list_tools()).tools} == set(MCP_TOOLS)
    finally:
        srv.should_exit = True
        await task


@pytest.mark.anyio
async def test_agent_connects_at_start_up_not_first_tool_call(tmp_path):
    """The agent CLI connects (initialize, tools/list) as it starts and may think for minutes
    before its first tool call. Any MCP message from the run's sandbox marks it RUNNING."""
    import httpx
    import uvicorn
    from engine_harness import Flow

    from legion_orch.server.web import build_mcp_app

    f = await Flow.create(tmp_path)
    run = f.run("intake")
    assert (run.status, run.stage) == ("STARTING", "LAUNCHING")
    token = f.ctl.auth.identity.tokens.issue(WorkloadBinding(
        sandbox=run.sandbox, change=f.ce.cid, task=run.ticket, role=run.role), "x")
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(await build_mcp_app(f.ctl), host="127.0.0.1",
                                        port=port, log_level="warning"))
    task = asyncio.create_task(srv.serve())
    while not srv.started:
        await asyncio.sleep(0.02)
    hdr = {"Accept": "application/json, text/event-stream"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-11-25", "capabilities": {},
        "clientInfo": {"name": "t", "version": "1"}}}
    try:
        async with httpx.AsyncClient() as c:
            await c.post(f"http://127.0.0.1:{port}/mcp", headers=hdr, json=body)
            assert (run.status, run.stage) == ("STARTING", "LAUNCHING")   # no identity
            await c.post(f"http://127.0.0.1:{port}/mcp", json=body,
                         headers=hdr | {"Authorization": f"Bearer {token}"})
    finally:
        srv.should_exit = True
        await task
    assert (run.status, run.stage) == ("ACTIVE", "RUNNING")


@pytest.mark.anyio
async def test_agent_listeners_keep_idle_connections_open(tmp_path):
    """The gateway relays each agent connection to one controller connection; if the controller
    closes it while the model is busy writing (uvicorn's default is 5 s idle), the agent's next
    request fails with ECONNRESET. The agent listeners use server.agent_keep_alive_s."""
    import http.client
    import time

    from engine_harness import Flow

    from legion_orch.config import ServerConfig
    from legion_orch.server.web import build_servers
    assert ServerConfig().agent_keep_alive_s >= 300

    f = await Flow.create(tmp_path)
    f.cfg.server.agent_keep_alive_s = 1            # short, to see the setting take effect
    servers = await build_servers(f.ctl)
    assert [s.config.timeout_keep_alive for s in servers[1:]] == [1, 1, 1, 1]
    mcp = servers[1]
    mcp.config.port = port = _free_port()
    task = asyncio.create_task(mcp.serve())
    while not mcp.started:
        await asyncio.sleep(0.02)

    def ping_twice(idle):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        hdr = {"Content-Type": "application/json", "Mcp-Protocol-Version": "2025-11-25",
               "Accept": "application/json, text/event-stream"}
        body = '{"jsonrpc":"2.0","id":1,"method":"ping"}'
        try:
            c.request("POST", "/mcp", body, hdr)
            c.getresponse().read()
            time.sleep(idle)
            try:
                c.request("POST", "/mcp", body, hdr)
                return c.getresponse().status
            except OSError as e:
                return type(e).__name__
        finally:
            c.close()
    try:
        assert await asyncio.to_thread(ping_twice, 0.2) == 200       # within the keep-alive
        assert await asyncio.to_thread(ping_twice, 2) != 200         # closed after 1 s idle
    finally:
        mcp.should_exit = True
        await task
