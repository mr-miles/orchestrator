# ruff: noqa: E501 – the fake user's and judge's prompts are prose
"""One scripted drafting session against the real controller and the real agents (M7,
docs/drafting-workspace/15-agent-sessions.md).

A controller with the ``local`` runner and the real agent CLI drafts a change on a small
repository through the intent, requirements and spec stages. A fake user, a model playing a
persona with hidden facts, acts only as a person can: through the browser API (answers, Agree,
Not sure, its own edits and comments, "That's all for now", Finalise) and the sign-offs. The
scenario scripts an edit made while the agent is working, a comment, and a rejected sign-off.
Afterwards the agents' logs are analysed for content trouble (Q63) and a judge model scores
the documents.

    .venv/bin/python scripts/drafting_sessions/session.py scripts/drafting_sessions/scenarios/<name>.json

The local runner gives the agents no isolation: run it only on a machine you don't mind them
using. Results: ``<out>/<scenario>/`` and the change's ``control/digests/session.json``.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import textwrap
import time
import traceback
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from legion_orch.config import load_config  # noqa: E402
from legion_orch.drafting import DraftError  # noqa: E402
from legion_orch.server import build_servers  # noqa: E402
from legion_orch.workflow.engine import Controller  # noqa: E402
from legion_orch.workflow.model import LIVE_RUN  # noqa: E402

STAGES = [("intent", "H-0", "explorer"), ("requirements", "H-1", "intake"), ("spec", "H-E1", "planner")]
MAX_ROUNDS = 14                    # user rounds per stage (each: answers, then the agent's turn)
MAX_STALLS = 3                     # agent turns in a row with nothing for the person and not done
SESSION_LIMIT_S = 4 * 3600
WRITE_TOOLS = {"section_set", "section_edit", "section_clear", "block_add", "block_retire",
               "block_retitle", "notes_append", "doc_retitle"}
FORMAT_CODES = {"format_mismatch", "list_broken", "table_broken", "table_columns", "invalid_json",
                "json_invalid", "bad_list", "bad_table"}
ARTEFACTS = [("literal \\n", re.compile(r"\\n")), ("literal \\\"", re.compile(r'\\"')),
             ("doubled backslash", re.compile(r"\\\\")),
             ("HTML entity", re.compile(r"&(?:amp|lt|gt|quot|apos|nbsp|#\d+|#x[0-9a-fA-F]+);"))]
NO_TOOLS = "Bash,Edit,Write,Read,Glob,Grep,WebFetch,WebSearch,Task,NotebookEdit,TodoWrite,Agent"


def log(name: str, msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] [{name}] {msg}", flush=True)


# ===================================================================================== models
def ask_model(prompt: str, timeout: int = 1800, tries: int = 2) -> tuple[Any, dict]:
    """A one-shot answer from the model CLI (no tools), parsed as JSON; tried again once if it
    times out or doesn't answer in JSON."""
    for attempt in range(tries):
        try:
            return _ask(prompt, timeout)
        except (subprocess.TimeoutExpired, ValueError, KeyError) as e:
            if attempt == tries - 1:
                raise
            log("model", f"no usable answer ({type(e).__name__}); asking again")
    raise AssertionError("unreachable")


def _ask(prompt: str, timeout: int) -> tuple[Any, dict]:
    # on stdin: a judge's prompt can pass the 128 KiB limit of one command-line argument
    p = subprocess.run(["claude", "-p", "--output-format", "json", "--disallowedTools", NO_TOOLS],
                       input=prompt, capture_output=True, text=True, timeout=timeout, cwd="/tmp")
    out = json.loads(p.stdout)
    text = out.get("result") or ""
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    body = m.group(1) if m else text
    start = min(i for i in (body.find("["), body.find("{")) if i >= 0)
    return json.loads(body[start:]), out


# ================================================================================== the user
class FakeUser:
    """The person, through the browser API only."""

    def __init__(self, sc: dict, base: str, name: str):
        self.sc, self.base, self.name = sc, base, name
        self.who = {"approver": sc["requester"], "client_id": f"tab-{sc['name']}"}
        self.c = httpx.AsyncClient(timeout=60)
        self.decisions: list[dict] = []
        self.cost = 0.0

    async def get(self, path: str) -> Any:
        r = await self.c.get(self.base + path)
        r.raise_for_status()
        return r.json()

    async def post(self, path: str, body: dict | None = None, method: str = "POST") -> Any:
        r = await self.c.request(method, self.base + path, json=self.who | (body or {}))
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {r.status_code} {r.text[:400]}")
        return r.json()

    async def documents(self, stage: str) -> dict[str, dict]:
        ov = await self.get("")
        out = {}
        for d in ov["documents"]:
            if d["stage"] in (stage, "intent", "requirements") and d["doc"] not in (
                    "risk", "oracle", "environment", "tickets"):
                doc = await self.get(f"/docs/{d['doc']}")
                out[d["doc"]] = {s["heading"]: s["content"] for s in doc["sections"] if s["content"]}
        return out

    async def answer_round(self, stage: str, questions: list[dict]) -> int:
        """The persona decides on the open cards; each decision goes through the API."""
        p = self.sc["persona"]
        docs = await self.documents(stage)
        prompt = f"""You are role-playing a person using a document workspace where an assistant
drafts {stage} documents for a change with them. Stay in character.

WHO YOU ARE: {p['who']}
HOW YOU BEHAVE: {p['style']}
WHAT YOU KNOW (true facts; use them when relevant, don't volunteer things not asked):
{json.dumps(p['facts'], indent=1)}
THINGS YOU GENUINELY DON'T KNOW OR HAVEN'T DECIDED:
{json.dumps(p.get('unknowns', []), indent=1)}

The workspace shows these open question cards. Some have a recommended answer. For each card choose ONE action:
- "agree": accept the recommendation as is (only if it is true / what you want; not possible without a recommendation).
- "answer": your own answer: "value" (an option value), "values" (several option values), "text" (free text,
  or a form's "fields": {{key: value}}), plus "other_text" when you pick "other".
- "not_sure": you don't know or can't decide.
If a question asks about your own situation or wishes and it isn't in your facts, answer as this person
plausibly would and add "improvised": true. If it asks you to decide how software should be built or work
technically and you have no real view, choose "not_sure" (you're not technical).
For a play-back (a yes/no "is this right?" summary): agree / answer "yes" only if it matches what you said;
otherwise answer {{"value": "no", "text": "what's wrong"}}.
Add "confusing": true and "why" on any card that was confusing or jargon-y.

What the documents say so far (for context):
{json.dumps(docs, indent=1)[:12000]}

Question cards:
{json.dumps([{k: q.get(k) for k in ('id', 'title', 'body', 'kind', 'options', 'allow_other', 'fields', 'recommendation')} for q in questions], indent=1)}

Reply with ONLY a JSON array: [{{"id": "Q-1", "action": "agree"|"answer"|"not_sure", "value"?, "values"?, "text"?, "fields"?, "other_text"?, "improvised"?, "confusing"?, "why"?}}]"""
        answers, out = await asyncio.to_thread(ask_model, prompt)
        self.cost += out.get("total_cost_usd") or 0
        by = {q["id"]: q for q in questions}
        done = 0
        for a in answers:
            q = by.get(a.get("id"))
            if q is None:
                continue
            try:
                if a["action"] == "agree" and q.get("recommendation"):
                    await self.post(f"/interview/{q['id']}/agree", {"if_hash": q["hash"]})
                elif a["action"] == "not_sure" or (a["action"] == "agree"):
                    await self.post(f"/interview/{q['id']}/not-sure", {"if_hash": q["hash"]})
                    a["action"] = "not_sure"
                else:
                    await self.post(f"/interview/{q['id']}/answer",
                                    {"answer": self._value(q, a), "if_hash": q["hash"]})
                done += 1
            except RuntimeError as e:
                a["refused"] = str(e)
                log(self.name, f"the API refused the person's {a.get('action')} on {q['id']}: {e}")
            self.decisions.append({"stage": stage, "question": {k: q.get(k) for k in (
                "id", "title", "kind", "options", "recommendation", "raised_by")}, "decision": a})
        return done

    @staticmethod
    def _value(q: dict, a: dict) -> dict:
        if q["kind"] == "form":
            fields = a.get("fields") or {}
            if not fields and a.get("text"):
                fields = {f["key"]: a["text"] for f in q.get("fields", [])[:1]}
            return {"fields": {k: str(v) for k, v in fields.items()}}
        if q["kind"] == "free_text":
            return {"text": a.get("text") or a.get("other_text") or str(a.get("value") or "")}
        if q["kind"] == "multi_choice":
            vals = a.get("values") or ([a["value"]] if a.get("value") else [])
            out: dict = {"values": vals}
        else:
            out = {"value": a.get("value") or ("other" if q.get("allow_other") else "")}
            if q["kind"] == "confirm" and out["value"] not in ("yes", "no"):
                out["value"] = "no" if a.get("text") else "yes"
        if a.get("other_text") or ("other" in (out.get("values") or [out.get("value")])):
            out["other_text"] = a.get("other_text") or a.get("text") or ""
        if q["kind"] == "confirm" and a.get("text") and out["value"] == "no":
            out["note"] = a["text"]
        return out

    async def edit(self, doc: str, section: str, content: str, hold_s: float) -> dict:
        """The person's own edit: lock (as an open editor does), save, keep the editor open a
        while, close."""
        cur = (await self.get(f"/docs/{doc}?sections={section}"))["sections"][0]
        await self.post(f"/docs/{doc}/sections/{section}/lock")
        try:
            out = await self.post(f"/docs/{doc}/sections/{section}",
                                  {"content": content, "if_hash": cur["hash"] or None}, "PUT")
            await asyncio.sleep(hold_s)
            return out
        finally:
            await self.post(f"/docs/{doc}/sections/{section}/lock", method="DELETE")


# ================================================================================ the session
class Session:
    def __init__(self, sc: dict, out: Path):
        self.sc, self.out, self.name = sc, out, sc["name"]
        self.events: list[dict] = []
        self.rejected: set[str] = set()
        self.t0 = time.time()

    def note(self, kind: str, **kw) -> None:
        self.events.append({"at": round(time.time() - self.t0, 1), "kind": kind} | kw)
        log(self.name, f"{kind} {json.dumps(kw)[:200]}")

    # ------------------------------------------------------------------------ set-up
    def make_repo(self, path: Path) -> None:
        path.mkdir(parents=True)
        for rel, text in self.sc["repo"].items():
            f = path / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(textwrap.dedent(text).lstrip("\n"))
        run = lambda *a: subprocess.run(["git", *a], cwd=path, check=True, capture_output=True)  # noqa: E731
        run("init", "-q", "-b", "main")
        run("-c", "user.email=s@s", "-c", "user.name=s", "add", "-A")
        run("-c", "user.email=s@s", "-c", "user.name=s", "commit", "-q", "-m", "init")

    def config(self, port: int):
        free = []
        for _ in range(5):
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                free.append(s.getsockname()[1])
        cfg = self.out / "orchestrator.yaml"
        cfg.write_text(textwrap.dedent(f"""
            project: m7-{self.name}
            workspaces: [{{name: app, source: {self.out / 'src-repo'}, base_branch: main}}]
            decision_owners: [{self.sc['requester']}, miles]
            state_dir: state
            assets_dir: {ROOT / 'assets'}
            workflow_doc: {ROOT / 'WORKFLOW.md'}
            server: {{host: 127.0.0.1, port: {port}, agent_host: 127.0.0.1, public_host: 127.0.0.1,
                      mcp_port: {free[0]}, git_port: {free[1]}, token_port: {free[2]},
                      a2a_port: {free[3]}}}
            limits: {{max_parallel: 3, run_timeout_s: 2400}}
            retrospective: {{auto: false}}
            sandbox:
              runner: local
              templates_dir: {ROOT / 'policies'}
              agent_bin: "{shutil.which('claude')}"
        """))
        return load_config(cfg)

    # ------------------------------------------------------------------------- waiting
    async def until(self, pred, what: str, timeout: float = 3600, every: float = 2.0) -> None:
        end = time.time() + timeout
        while not pred():
            if time.time() > end or time.time() - self.t0 > SESSION_LIMIT_S:
                raise TimeoutError(f"waiting for {what}")
            waiting = [k for k, t in self.ce.st.tickets.items() if t.status == "waiting"]
            if waiting and not self.ce.signoffs_waiting():
                why = {k: self.ce.st.tickets[k].waiting for k in waiting}
                raise RuntimeError(f"waiting for {what}, but tickets wait on a human: {why}")
            await asyncio.sleep(every)

    def stage(self, stage: str) -> dict:
        try:
            return self.ctl.drafts._stage(self.ce.cid, stage)
        except DraftError:                  # the workspace isn't set up yet
            return {"stage": stage, "state": "not_started", "ticket_id": None}

    def busy(self, stage: str) -> bool:
        """The stage's agent is working, or a wake for it is pending."""
        key = (self.ce.cid, stage)
        sch = self.ctl.drafting_turns.scheduler
        ticket = self.stage(stage)["ticket_id"]
        live = any(r.ticket == ticket and r.status in LIVE_RUN for r in self.ce.runs.values())
        return live or key in sch.running or key in sch.pending

    def drafting_runs(self, stage: str) -> list:
        ticket = self.stage(stage)["ticket_id"]
        return [r for r in self.ce.runs.values() if r.ticket == ticket and r.drafting]

    async def turn(self, stage: str, user: FakeUser, n_before: int) -> None:
        """Wait for the agent's next turn on the stage to start and end; play the scripted
        edit while it runs."""
        try:
            await self.until(lambda: len(self.drafting_runs(stage)) > n_before,
                             f"{stage}: a turn to start", 120, 1)
        except TimeoutError:
            if not self.busy(stage):
                self.note("no_turn", stage=stage)
                return
        idx = len(self.drafting_runs(stage))
        for ev in self.sc.get("script", []):
            if ev["stage"] == stage and ev["action"] == "edit_during_turn" and ev["turn"] == idx \
                    and not ev.get("_done") and self.busy(stage):
                ev["_done"] = True
                await asyncio.sleep(ev.get("delay_s", 20))
                try:
                    out = await user.edit(ev["doc"], ev["section"], ev["content"], ev.get("hold_s", 20))
                    self.note("user_edit", stage=stage, turn=idx, section=ev["section"], ok=out.get("ok"))
                except Exception as e:      # noqa: BLE001 – recorded, the session goes on
                    self.note("user_edit_refused", stage=stage, section=ev["section"], error=str(e)[:300])
        await self.until(lambda: not self.busy(stage), f"{stage}: the turn to end", 3600)

    # -------------------------------------------------------------------------- stages
    async def earlier(self, stage: str, user: FakeUser) -> bool:
        """An earlier stage reopened by feedback (R3: the later stage's agent sent it back) is
        the person's to answer first; the later stage waits meanwhile. True if there was one."""
        names = [s for s, _, _ in STAGES]
        for s, signoff, _ in STAGES[:names.index(stage)]:
            if self.stage(s)["state"] == "drafting":
                self.note("earlier_stage_reopened", stage=s, while_on=stage,
                          ticket=self.stage(s)["ticket_id"])
                await self.stage_through_signoff(s, signoff, user)
                return True
        return False

    async def wait_drafting(self, stage: str, user: FakeUser) -> None:
        """Until the stage is being drafted, driving any earlier stage reopened meanwhile."""
        end = time.time() + 3600
        while self.stage(stage)["state"] != "drafting":
            if await self.earlier(stage, user):
                continue
            if time.time() > end:
                raise TimeoutError(f"waiting for {stage} drafting")
            await self.until(lambda: self.stage(stage)["state"] == "drafting" or any(
                self.stage(s)["state"] == "drafting" for s, _, _ in STAGES
                if s != stage), f"{stage} drafting", 3600, 2)

    async def draft(self, stage: str, user: FakeUser) -> None:
        """The person and the agent draft the stage until it's finalised."""
        await self.wait_drafting(stage, user)
        self.note("stage_drafting", stage=stage, ticket=self.stage(stage)["ticket_id"])
        rounds = stalls = 0
        await self.turn(stage, user, 0)
        while True:
            if await self.earlier(stage, user) or self.stage(stage)["state"] != "drafting":
                await self.wait_drafting(stage, user)
                stalls = 0
                await self.turn(stage, user, len(self.drafting_runs(stage)) - 1)
                continue
            for ev in self.sc.get("script", []):
                if ev["stage"] == stage and ev["action"] == "comment" and ev["after_round"] == rounds \
                        and not ev.get("_done"):
                    ev["_done"] = True
                    await user.post("/comments", {"doc": ev["doc"], "section": ev["section"],
                                                  "text": ev["text"]})
                    self.note("user_comment", stage=stage, section=ev["section"])
            qs = [q for q in (await user.get(f"/interview?stage={stage}&status=open"))["questions"]
                  if not q.get("not_sure")]
            n = len(self.drafting_runs(stage))
            if qs:
                rounds += 1
                stalls = 0
                done = await user.answer_round(stage, qs)
                self.note("user_round", stage=stage, round=rounds, questions=len(qs), acted=done)
                await user.post("/interview/done-for-now")
            else:
                check = await user.get(f"/stages/{stage}/check")
                if check["complete"]:
                    out = await user.post(f"/stages/{stage}/finalise")
                    self.note("finalised", stage=stage, note=str(out)[:200])
                    return
                stalls += 1
                self.note("stall", stage=stage, issues=[i["message"] for i in check["issues"]][:6])
                if stalls > MAX_STALLS:
                    raise RuntimeError(f"{stage}: the agent stopped with the stage incomplete: "
                                       f"{[i['message'] for i in check['issues']]}")
                await user.post("/interview/done-for-now")
            if rounds > MAX_ROUNDS:
                raise RuntimeError(f"{stage}: more than {MAX_ROUNDS} rounds")
            await self.turn(stage, user, n)

    def signoff_live(self, base: str) -> str | None:
        """The waiting sign-off for ``base``: ``H-1``, or ``H-1.2`` after feedback reopened it."""
        return next((t for t in self.ce.signoffs_waiting()
                     if t == base or t.startswith(base + ".")), None)

    async def stage_through_signoff(self, stage: str, base: str, user: FakeUser) -> None:
        while True:
            signoff = self.signoff_live(base) or base
            state = self.stage(stage)["state"]
            if state == "accepted" and signoff not in self.ce.signoffs_waiting():
                return                              # (a resumed session: done before)
            if state not in ("awaiting_signoff", "publishing"):
                await self.draft(stage, user)
            # published and waiting for sign-off, or back to drafting (the critique's feedback)
            await self.until(lambda: self.signoff_live(base)
                             or self.stage(stage)["state"] == "drafting", f"{base}", 5400, 3)
            signoff = self.signoff_live(base)
            if signoff is None:
                self.note("back_to_drafting", stage=stage, why="feedback before sign-off")
                continue
            rej = next((e for e in self.sc.get("script", []) if e["action"] == "reject"
                        and e["signoff"] == base), None)
            if rej and base not in self.rejected:
                self.rejected.add(base)
                await self.ce.human_action(signoff, "reject", self.sc["requester"],
                                           {"reason": rej["reason"]})
                self.note("rejected", signoff=signoff, reason=rej["reason"])
                continue
            await self.ce.human_action(signoff, "approve", self.sc["requester"])
            self.note("approved", signoff=signoff)
            return

    # ---------------------------------------------------------------------------- run
    async def run(self, resume: bool = False) -> dict:
        prior: dict = {}
        if resume:
            prior = json.loads((self.out / "report.json").read_text())
            self.events = prior["events"] + [{"at": 0, "kind": "resumed"}]
            self.rejected = {e["signoff"].split(".")[0] for e in self.events if e["kind"] == "rejected"}
            for ev in self.sc.get("script", []):         # the person's moves already made
                ev["_done"] = any(e["kind"] in ("user_edit", "user_edit_refused", "user_comment")
                                  and e.get("stage") == ev["stage"]
                                  and e.get("section") == ev.get("section") for e in self.events)
            self.t0 -= prior["minutes"] * 60
        else:
            if self.out.exists():
                shutil.rmtree(self.out)
            self.out.mkdir(parents=True)
            self.make_repo(self.out / "src-repo")
        if resume:            # the same ports: a reused sandbox's clone points at them
            cfg = load_config(self.out / "orchestrator.yaml")
            port = cfg.server.port
        else:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            cfg = self.config(port)
        os.chdir(self.out)
        self.ctl = ctl = Controller(cfg)        # the server's start-up loads the changes
        servers = await build_servers(ctl, log_level="warning")
        task = asyncio.gather(*(srv.serve() for srv in servers))
        error = None
        try:
            await asyncio.sleep(2)
            if resume:
                for _ in range(120):                 # the server's start-up loads it
                    if ctl.changes:
                        break
                    await asyncio.sleep(1)
                self.ce = next(iter(ctl.changes.values()))
            else:
                self.ce = await ctl.start_change(self.sc["goal"], "app", requester=self.sc["requester"])
            base = f"http://127.0.0.1:{port}/api/changes/{self.ce.cid}/drafts"
            user = FakeUser(self.sc, base, self.name)
            self.user = user
            if resume:
                user.decisions = json.loads((self.out / "decisions.json").read_text())
                user.cost = prior.get("user_cost_usd") or 0
                for tid, t in self.ce.st.tickets.items():
                    if t.status == "waiting" and tid not in self.ce.signoffs_waiting():
                        out = await self.ce.human_action(tid, "retry", self.sc["requester"])
                        self.note("operator_retry", ticket=tid, waiting=str(t.waiting), note=out.note)
            for stage, signoff, _ in STAGES:
                if stage == "intent" and self.sc.get("mode") == "draft_first" \
                        and self.stage("intent")["state"] in ("not_started", "drafting"):
                    await self.until(lambda: self.stage("intent")["state"] == "drafting", "intent", 600)
                    await user.post("/stages/intent/mode", {"mode": "draft_first"})
                await self.stage_through_signoff(stage, signoff, user)
        except Exception as e:     # noqa: BLE001 – a failed session is still reported
            error = f"{type(e).__name__}: {e}"
            self.note("error", error=error, tb=traceback.format_exc()[-1500:])
        finally:
            for srv in servers:
                srv.should_exit = True
            for r in self.ce.runs.values() if hasattr(self, "ce") else []:
                if r.status in LIVE_RUN:
                    self.note("still_running", run=r.id, role=r.role)
            try:
                await asyncio.wait_for(task, 30)
            except Exception:      # noqa: BLE001
                pass
        return self.report(error)

    # ------------------------------------------------------------------------- report
    def report(self, error: str | None) -> dict:
        ce, d = self.ce, self.ctl.drafts
        runs = []
        calls: list[dict] = []
        for r in sorted(ce.runs.values(), key=lambda r: r.id):
            text = ce.stored_log(r.id) or ""
            dg = analyse_log(text)
            stage = next((s for s, _, role in STAGES if role == r.role), None)
            runs.append({"run": r.id, "role": r.role, "ticket": r.ticket, "drafting": r.drafting,
                         "stage": stage, "status": r.status, "cost_usd": dg["cost_usd"],
                         "turns": dg["num_turns"], "seconds": dg["seconds"],
                         "drafting_calls": len(dg["calls"]),
                         "refused": sum(not c["ok"] for c in dg["calls"])})
            calls += [c | {"run": r.id, "role": r.role} for c in dg["calls"]]
        docs = {}
        for rec in d._docs(ce.cid):
            docs[rec["doc"]] = d.render(ce.cid, rec["doc"], rec=rec)
        published = {}
        for m in ce.docs.list(f"changes/{ce.cid}/tickets/"):
            if m.path.endswith(".md") and "/supporting/" not in m.path:
                published[m.path.split(f"changes/{ce.cid}/", 1)[1]] = ce.docs.read(m.path).content
        trouble = content_trouble(calls, published)
        questions = self.ctl.interview.questions(ce.cid) if self.ctl.interview else {}
        rep = {
            "scenario": self.name, "error": error, "minutes": round((time.time() - self.t0) / 60, 1),
            "stages": {s: self.stage(s)["state"] for s, _, _ in STAGES},
            "turns_per_stage": {s: len([r for r in runs if r["stage"] == s and r["drafting"]])
                                for s, _, _ in STAGES},
            "runs": runs,
            "agent_cost_usd": round(sum(r["cost_usd"] or 0 for r in runs), 2),
            "user_cost_usd": round(self.user.cost, 2) if hasattr(self, "user") else 0,
            "questions": len(questions),
            "answers": summarise_decisions(self.user.decisions if hasattr(self, "user") else []),
            "drafting_calls": len(calls),
            "writes": sum(c["tool"] in WRITE_TOOLS for c in calls),
            "refused": _count(c["code"] for c in calls if not c["ok"]),
            "retries": trouble["retries"],
            "content_trouble": trouble,
            "events": self.events,
        }
        (self.out / "drafts").mkdir(exist_ok=True)
        for k, v in docs.items():
            (self.out / "drafts" / (k.replace("/", "_") + ".md")).write_text(v)
        (self.out / "published.json").write_text(json.dumps(published, indent=1))
        (self.out / "calls.json").write_text(json.dumps(calls, indent=1))
        (self.out / "decisions.json").write_text(json.dumps(
            self.user.decisions if hasattr(self, "user") else [], indent=1))
        (self.out / "questions.json").write_text(json.dumps(list(questions.values()), indent=1))
        (self.out / "report.json").write_text(json.dumps(rep, indent=1))
        try:
            ce.write_record("control/digests/session.json", rep)     # with Legion's run digests
        except Exception as e:      # noqa: BLE001
            log(self.name, f"couldn't store the session digest: {e}")
        return rep


def _count(xs) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


def summarise_decisions(ds: list[dict]) -> dict:
    acts = _count(x["decision"].get("action", "?") for x in ds)
    return acts | {"improvised": sum(bool(x["decision"].get("improvised")) for x in ds),
                   "confusing": [(x["question"]["id"], x["decision"].get("why"))
                                 for x in ds if x["decision"].get("confusing")]}


# ============================================================================ log analysis
def analyse_log(text: str) -> dict:
    """The drafting tool calls of one run's stream-json log: tool, doc, section, ok, error code
    and issue codes, and the content written."""
    started: dict[str, dict] = {}
    calls: list[dict] = []
    cost = turns = secs = None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        t = ev.get("type")
        if t == "assistant":
            for c in (ev.get("message") or {}).get("content") or []:
                if isinstance(c, dict) and c.get("type") == "tool_use" \
                        and str(c.get("name", "")).startswith("mcp__drafting__"):
                    started[c["id"]] = {"tool": c["name"].removeprefix("mcp__drafting__"),
                                        "input": c.get("input") or {}}
        elif t == "user":
            for c in (ev.get("message") or {}).get("content") or []:
                if not isinstance(c, dict) or c.get("type") != "tool_result":
                    continue
                call = started.pop(c.get("tool_use_id"), None)
                if call is None:
                    continue
                raw = c.get("content")
                body = raw if isinstance(raw, str) else "".join(
                    x.get("text", "") for x in raw or [] if isinstance(x, dict))
                try:
                    res = json.loads(body)
                except (json.JSONDecodeError, TypeError):
                    res = {"ok": not c.get("is_error"), "text": body[:300]}
                err = (res.get("error") or {}) if isinstance(res, dict) else {}
                ok = not c.get("is_error") and not (isinstance(res, dict) and res.get("ok") is False)
                inp = call["input"]
                calls.append({
                    "tool": call["tool"], "doc": inp.get("doc"),
                    "section": inp.get("section") or inp.get("block_id"), "ok": ok,
                    "code": None if ok else (err.get("code") or ("tool_error" if c.get("is_error")
                                                                 else "error")),
                    "issues": [i.get("code") for i in (err.get("data") or {}).get("issues", [])
                               if isinstance(i, dict)],
                    "message": None if ok else str(err.get("message") or body)[:300],
                    "content": inp.get("content") if isinstance(inp.get("content"), str) else None,
                    "chars": len(json.dumps(inp))})
        elif t == "result":
            cost = (cost or 0) + (ev.get("total_cost_usd") or 0)
            turns = (turns or 0) + (ev.get("num_turns") or 0)
            secs = (secs or 0) + (ev.get("duration_ms") or 0) / 1000
    return {"calls": calls, "cost_usd": round(cost or 0, 3), "num_turns": turns,
            "seconds": round(secs or 0, 1)}


def is_content_trouble(c: dict) -> bool:
    """Refused because of how the content was passed (15 § The threshold), not what it said."""
    return (c["code"] in ("find_none", "find_ambiguous")
            or (c["code"] == "invalid" and bool(set(c["issues"]) & FORMAT_CODES))
            or (c["code"] == "invalid" and bool(re.search(r"JSON|format|list|table|escap|HTML|code block",
                                                          c["message"] or "", re.I))))


def infra(c: dict) -> bool:
    """Refused by the platform, not for the content: the run's identity (Legion's own errors)."""
    return c["code"] == "tool_error" and bool(re.search(r"no live run|identity|sandbox", c["message"] or ""))


def without_code(text: str) -> str:
    """Markdown with its fenced code blocks and inline code spans removed."""
    text = re.sub(r"^(```|~~~).*?^\1[^\n]*$", "", text, flags=re.S | re.M)
    return re.sub(r"(`+)(?!`).+?(?<!`)\1(?!`)", "", text, flags=re.S)


def content_trouble(calls: list[dict], published: dict[str, str]) -> dict:
    """The Q63 measures (15 § The threshold)."""
    writes = [c for c in calls if c["tool"] in WRITE_TOOLS]
    fmt = [c for c in writes if not c["ok"] and is_content_trouble(c)]
    retries = longest = 0
    gave_up: list[dict] = []           # content trouble the agent didn't get past
    gave_up_other: list[dict] = []     # refused for what it said or where (a decision, a state)
    infra_errors: list[dict] = []
    by_run: dict[str, list[dict]] = {}
    for c in calls:
        by_run.setdefault(c["run"], []).append(c)
    for rcalls in by_run.values():
        streak: dict[tuple, int] = {}
        for i, c in enumerate(rcalls):
            if c["tool"] not in WRITE_TOOLS:
                continue
            key = (c["doc"], c["section"])
            if not c["ok"]:
                streak[key] = streak.get(key, 0) + 1
                longest = max(longest, streak[key])
                later = rcalls[i + 1:]
                if any(x["tool"] == c["tool"] and (x["doc"], x["section"]) == key for x in later):
                    retries += 1
                if infra(c):
                    infra_errors.append({k: c[k] for k in ("run", "tool", "doc", "section", "message")})
                elif c["code"] not in ("conflict", "section_locked", "needs_user_confirmation",
                                       "stage_readonly", "stale_ticket") and not any(
                        x["ok"] and x["tool"] in WRITE_TOOLS and (x["doc"], x["section"]) == key
                        for x in later):
                    item = {k: c[k] for k in ("run", "tool", "doc", "section", "code", "message")}
                    (gave_up if is_content_trouble(c) else gave_up_other).append(item)
            else:
                streak[key] = 0
    artefacts = []
    for path, text in published.items():
        text = without_code(text)            # code shows its own escapes on purpose
        for name, rx in ARTEFACTS:
            for m in rx.finditer(text):
                artefacts.append({"path": path, "kind": name,
                                  "context": text[max(0, m.start() - 40):m.end() + 40]})
    escapes = [{"path": p, "context": t[max(0, m.start() - 30):m.end() + 30]}
               for p, t in published.items()
               for m in re.finditer(r"\\[*_`\[\]#|<>]", without_code(t))]
    return {"writes": len(writes), "format_refusals": len(fmt),
            "format_refusal_rate": round(len(fmt) / len(writes), 3) if writes else 0.0,
            "format_refused_calls": [{k: c[k] for k in ("tool", "doc", "section", "code", "issues",
                                                        "message")} for c in fmt],
            "retries": retries, "longest_attempt_streak": longest, "gave_up": gave_up,
            "gave_up_other": gave_up_other, "infra_errors": infra_errors,
            "artefacts": artefacts, "markdown_escapes": escapes[:20],
            "largest_write_chars": max((c["chars"] for c in writes), default=0)}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    ap.add_argument("--out", default=str(ROOT / ".m7-runs"))
    ap.add_argument("--resume", action="store_true",
                    help="continue a stopped session from its saved state (a ticket waiting on a "
                         "platform error is retried, as an operator would)")
    a = ap.parse_args()
    sc = json.loads(Path(a.scenario).read_text())
    out = Path(a.out).resolve() / sc["name"]
    rep = await Session(sc, out).run(resume=a.resume)
    print(json.dumps({k: rep[k] for k in ("scenario", "error", "minutes", "stages", "turns_per_stage",
                                          "agent_cost_usd", "drafting_calls", "writes", "refused")},
                     indent=1), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
