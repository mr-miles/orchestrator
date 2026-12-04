"""ChangeEngine: one change's facade – the one public surface of its layers (compose.py).

It is the change's :class:`ChangeCore` (state, documents, events: the :class:`ChangeView`)
and fronts three parts:

* :class:`TicketFlow` – the workflow (its tickets) and what decision owners decide
* :class:`Reports` – what agents write and report over MCP (recorded on their runs)
* :class:`RunLifecycle` – run logs, and failing live runs after a restart
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ...sandbox import GatewaySandbox
from ...store import DocCheck, DocVersion
from ...util import now_iso
from .. import context, scope
from ..assets import DEFAULT_WORKFLOW
from ..model import (
    LIVE_RUN,
    V_FINAL,
    V_LIVE,
    AgentQuestion,
    Change,
    ChangeStatus,
    FailureSource,
    Run,
    VerificationRun,
)
from ..results import ActionResult, ReportOutcome
from .base.common import WorkflowError
from .base.core import ChangeCore
from .base.shared import EngineHost, Services
from .compose import compose
from .services.verification import AGENT, HEAD_CHECK, PUSH
from .services.verification import record_path as verification_path

if TYPE_CHECKING:
    from .flow import Signoffs, TicketFlow
    from .services.agents import AgentRunner, RunTasks
    from .services.reports import Reports
    from .services.resolver import Resolver
    from .services.runs import RunLifecycle
    from .services.verification import Verifications


class ChangeEngine(ChangeCore):
    """Workflow state machine for one change; all durable state goes to the store.

    It is the change's :class:`ChangeCore` plus its collaborators, and the one public surface:
    the controller, the servers and the role handlers (as :class:`RoleContext`) use only the
    methods below. It is given the shared :class:`Services` (the dispatcher among them) and an
    :class:`EngineHost` for the few controller operations it needs (background tasks, run
    ids)."""

    def __init__(self, svc: Services, host: EngineHost, cid: str):
        super().__init__(svc, host, cid)
        self._flow: TicketFlow
        self._signoffs: Signoffs
        self._reports: Reports
        self._lifecycle: RunLifecycle
        self._verifications: Verifications
        self._tasks: RunTasks
        self._agent_runner: AgentRunner
        self._resolver: Resolver
        compose(self)                # its layers (compose.py); it fronts only these

    # ------------------------------------------------------------------ controller
    def load(self) -> None:
        """Rebuild this change's state from the store (on controller start)."""
        self.st.load()
        self.projections.replay()   # the fields copied from documents (base/projections.py)
        self.st.runs_loaded()       # and the runs, from their documents
        self._flow.load()           # the tickets, checked
        if self.change is not None:  # what was traced before the restart is not traced again
            self.trace.resume(self.runs, ended=self.change.status != ChangeStatus.ACTIVE)

        self.seed_attention()

    def start(self, goal: str, workspace: str, workflow: str = DEFAULT_WORKFLOW,
              requester: str | None = None) -> None:
        """Initialise a new change in ``workspace`` (the caller holds the lock): its skeleton;
        once the workspace is synced (its base), its root starts."""
        self.st.change = Change(id=self.cid, goal=goal, workspace=workspace, workflow=workflow,
                                requester=requester or None)
        self.trace.begin(workspace)
        self._agent_runner.open_change()                     # its orchestrator, its resolver
        self.write_record("control/goal.md", f"# Goal\n\n{goal}\n\nWorkspace: `{workspace}`\n")
        self._flow.start()
        self.event("change", f"change {self.cid} started in {workspace}")
        self.save()

    def adopt_sandboxes(self, found: dict[str, GatewaySandbox], complete: bool) -> None:
        """On start, before :meth:`recover`: the change's sandboxes as the gateway lists them
        (the caller holds the lock)."""
        self._lifecycle.adopt_sandboxes(found, complete)

    def recover(self) -> None:
        """After a restart the agent processes are gone, so live runs end (the controller's
        error: their tickets run them again, at the same attempt – never an attempt of theirs);
        then every ticket under way goes on (R14). The caller holds the lock."""
        for run in self.runs.values():
            if run.status in LIVE_RUN:
                self._lifecycle.fail_run(run, "controller restarted while the run was live",
                                         FailureSource.CONTROLLER)
        self._verifications.recover()             # verifications in flight are gone
        for q in self.change.questions.values():  # their A2A tasks lived in memory
            if q.open:
                self._withdraw(q, "the controller restarted: the asking agent's task is gone")
        self.save()
        self.spawn(self._flow.recover())

    # ------------------------------------------------------------------ agents (MCP)
    async def agent_write(self, run: Run, path: str, content: str, base_version: int | None,
                          dry_run: bool = False) -> DocVersion | DocCheck:
        return await self._reports.agent_write(run, path, content, base_version, dry_run)

    def connected(self, run: Run) -> None:
        self._reports.connected(run)

    def progress(self, run: Run, message: str, percent: float | None) -> None:
        self._reports.progress(run, message, percent)

    async def handle_report(self, run_id: str, status: str, summary: str, attestations: list[str],
                            data: dict | None, blocked_reason: str | None,
                            missing_decision: str | None, dry_run: bool = False,
                            outputs: dict | None = None) -> ReportOutcome:
        return await self._reports.handle_report(run_id, status, summary, attestations, data,
                                                 blocked_reason, missing_decision, dry_run,
                                                 outputs)

    async def test_defect(self, run: Run, tests: list[str], reason: str) -> dict:
        """The oracle confirms some of its tests are wrong: a fix follows (TicketFlow)."""
        return await self._flow.test_defect(run, tests, reason)

    # ------------------------------------------------------------------ where a ticket stands
    def ticket_status(self, ticket_id: str) -> dict:
        """A ticket as it is now (workflow/context.py); WorkflowError for an unknown ticket."""
        try:
            return context.ticket_status(self, ticket_id)
        except KeyError:
            raise WorkflowError(f"unknown ticket {ticket_id}") from None

    def workflow_context(self, ticket_id: str) -> dict:
        """How a ticket fits the change (workflow/context.py)."""
        try:
            return context.workflow_context(self, ticket_id)
        except KeyError:
            raise WorkflowError(f"unknown ticket {ticket_id}") from None

    # ------------------------------------------------------------------ inboxes (services/inbox.py)
    def task_view(self, run: Run) -> dict:
        """The run's task as the agent's inbox shows it."""
        return self._tasks.view(run)

    async def reply_task(self, run: Run, state: str, text: str) -> dict:
        """The agent's a2a_reply on its run's task: it gives up, or is answered (its accepted
        report ended the task; or what is missing – an ask-again)."""
        async with self.lock:
            return self._tasks.reply(run, state, text)

    def republish_cards(self) -> None:
        """A card catalog subscribed (a restart): the cards the workflow has open, again."""
        self._agent_runner.replay()

    # ------------------------------------------------------------------ verification service
    async def pushed(self, run_id: str, sha: str) -> VerificationRun | None:
        """A run pushed its branch to ``sha`` (the git remote): a build's tip is verified (once
        per sha; a newer push cancels the older tip's that has not started)."""
        async with self.lock:
            run = self.runs.get(run_id)
            t = self.tickets.t.get(run.ticket) if run and self.st.tickets else None
            commands = (t.work.get("verification") if t else None) or []
            if not commands or not run.branch or self.change.status != "ACTIVE":
                return None
            svc = self._verifications
            v = svc.request(svc.key(sha, commands), f"push:{run.id}", PUSH, node=t.id,
                            branch=run.branch)
            self.save()
            return v

    def verification_key_for(self, run: Run, sha: str):
        """The key an agent's request verifies: its ticket's commands at ``sha``."""
        t = self.tickets.t.get(run.ticket)
        commands = (t.work.get("verification") if t else None) or []
        if not commands:
            raise WorkflowError(f"{run.ticket} has no verification commands of its own (only "
                                "builds do)")
        return self._verifications.key(sha, commands)

    async def request_verification(self, run: Run, sha: str) -> VerificationRun:
        """An agent asks for its step's commands to be verified at ``sha`` (MCP): its result if
        verified already, else queued (lowest priority), within the run's request limit."""
        async with self.lock:
            key = self.verification_key_for(run, sha)
            svc = self._verifications
            known = svc.latest(key)
            if not (known and (known.state in V_FINAL or known.state in V_LIVE)):
                limit = self.cfg.limits.verification_requests_per_run
                if run.verification_requests >= limit:
                    raise WorkflowError(f"this run asked for {limit} verifications already "
                                        "(limits.verification_requests_per_run)")
                run.verification_requests += 1
            v = svc.request(key, f"agent:{run.id}", AGENT, node=run.ticket)
            self.save()
            return v

    def latest_verification(self, run: Run, sha: str) -> VerificationRun | None:
        """The latest verification of ``run``'s step commands at ``sha`` (as the key is now)."""
        return self._verifications.latest(self.verification_key_for(run, sha))

    def verifications(self, sha: str | None = None) -> list[VerificationRun]:
        runs = list(self.change.verifications.values())
        return [r for r in runs if r.sha == sha] if sha else runs

    def verification_record(self, vid: str) -> dict | None:
        """A finished verification's whole record (command output included)."""
        path = verification_path(vid)
        return self.json_doc(path) if self.latest(path) else None

    async def reverify(self, vid: str, approver: str) -> VerificationRun:
        """A decision owner runs a verification again (a new attempt): a flaky result is
        challenged, the attempts stay visible."""
        async with self.lock:
            if approver not in self.cfg.decision_owners:
                raise WorkflowError(f"approver {approver!r} is not a decision owner "
                                    f"({', '.join(self.cfg.decision_owners)})")
            old = self.change.verifications.get(vid)
            if old is None:
                raise WorkflowError(f"unknown verification {vid}")
            svc = self._verifications
            v = svc.request(svc.key(old.sha, old.commands), f"operator:{approver}", HEAD_CHECK,
                            node=old.node, force=True)
            self.save()
            return v

    # ------------------------------------------------------------------ A2A (server/a2a.py)
    def agent_state(self, ticket_id: str, role: str) -> str | None:
        """A ticket's agent as an A2A recipient: "live", "idle" or None (see RunLifecycle)."""
        return self._lifecycle.agent_state(ticket_id, role)

    def ask_human(self, qid: str, ticket_id: str, role: str, run: str | None,
                  question: str) -> AgentQuestion:
        """Record an agent's question for a decision owner (the caller holds the lock): it is an
        attention item until answered or withdrawn."""
        q = AgentQuestion(id=qid, ticket=ticket_id, role=role, run=run, question=question)
        self.change.questions[qid] = q
        self.event("a2a", f"{ticket_id} ({role}) asks: {question[:200]}", ticket_id, run)
        self.save()
        return q

    def request_scope(self, qid: str, ticket_id: str, role: str, run: str | None,
                      paths: list[str], reason: str) -> AgentQuestion | None:
        """A build asks for files outside its scope (the caller holds the lock): a decision
        owner approves or denies it (workflow/scope.py). None: they are in its scope already.
        WorkflowError: the request cannot be made (the oracle's tests, a closed ticket …)."""
        t = self.tickets.t.get(ticket_id)
        if t is None:
            raise WorkflowError(f"unknown ticket {ticket_id}")
        try:
            new, warnings = scope.request(self, t, paths, reason)
        except ValueError as e:
            raise WorkflowError(str(e)) from None
        if not new:
            return None
        q = AgentQuestion(id=qid, ticket=ticket_id, role=role, run=run, question=reason.strip(),
                          kind="scope", paths=new, before=list(t.work.get("files_modified", [])),
                          warnings=warnings)
        self.change.questions[qid] = q
        self.event("scope", f"{ticket_id} asks to change {', '.join(new)}: {reason[:200]}",
                   ticket_id, run)
        self.save()
        return q

    async def answer_question(self, qid: str, answer: str, approver: str,
                              decision: str | None = None) -> AgentQuestion:
        """A decision owner's answer: to a question, its text; to a scope request (``kind``
        scope), ``approve`` – its paths join the build's files – or ``deny``, with the reason."""
        async with self.lock:
            if approver not in self.cfg.decision_owners:
                raise WorkflowError(f"approver {approver!r} is not a decision owner "
                                    f"({', '.join(self.cfg.decision_owners)})")
            q = self.change.questions.get(qid)
            if q is None:
                raise WorkflowError(f"unknown question {qid}")
            if not q.open:
                raise WorkflowError(f"question {qid} was already "
                                    + ("answered" if q.answer is not None else "withdrawn"))
            if q.kind == "scope":
                if decision not in ("approve", "deny"):
                    raise WorkflowError("a scope request is approved or denied (decision)")
                if decision == "deny" and not answer.strip():
                    raise WorkflowError("a denial needs a reason")
                t = self.tickets.t.get(q.ticket)
                if decision == "approve":
                    if t is None or t.status in scope.CLOSED:
                        raise WorkflowError(f"{q.ticket} has finished: its scope is settled")
                    scope.approve(t, q.paths)
                    text = (f"approved by {approver}: you may change {', '.join(q.paths)} – they "
                            "are in your files_modified now"
                            + (f". {answer.strip()}" if answer.strip() else ""))
                else:
                    text = (f"denied by {approver}: {answer.strip()} – work within your scope, or "
                            "report BLOCKED if your contract cannot be met in it")
                q.approved = decision == "approve"
                q.answer, q.answered_by, q.answered_at = text, approver, now_iso()
                self.event("scope", f"{approver} {decision}d {q.ticket}'s request for "
                           f"{', '.join(q.paths)}" + (f": {answer.strip()[:200]}"
                                                      if answer.strip() else ""), q.ticket, q.run)
                self.save()
                return q
            if not answer.strip():
                raise WorkflowError("answer is required")
            q.answer, q.answered_by, q.answered_at = answer.strip(), approver, now_iso()
            self.event("a2a", f"{approver} answered {q.ticket}: {answer.strip()[:200]}", q.ticket,
                       q.run)
            self.save()
            return q

    def withdraw_question(self, qid: str, reason: str) -> None:
        """The asker can no longer receive the answer (the caller holds the lock)."""
        q = self.change.questions.get(qid)
        if q is not None and q.open:
            self._withdraw(q, reason)
            self.save()

    def _withdraw(self, q: AgentQuestion, reason: str) -> None:
        q.withdrawn = reason
        self.event("a2a", f"question from {q.ticket} withdrawn: {reason}", q.ticket, q.run)

    # ------------------------------------------------------------------ operators (web)
    async def human_action(self, ticket_id: str, action: str, approver: str,
                           payload: dict | None = None) -> ActionResult:
        """A decision owner's action on a ticket (a sign-off's decision, a remedy)."""
        note = await self._flow.act(ticket_id, action, approver, payload)
        t = self.tickets.t.get(ticket_id)
        return ActionResult(note=note, status=str(t.status) if t else None)

    async def change_action(self, action: str, approver: str,
                            payload: dict | None = None) -> ActionResult:
        """A decision owner's action on the change: pause, resume, abandon, replan."""
        return ActionResult(note=await self._flow.change_action(action, approver, payload))

    def signoffs_waiting(self) -> dict[str, dict]:
        """The sign-offs waiting for a decision owner: ticket -> what it shows (its subjects)."""
        return {tid: {"subjects": subjects, "attempt": work.attempt}
                for tid, (work, subjects, _) in self._signoffs.waiting.items()}

    def log_tail(self, run_id: str, lines: int = 200) -> str:
        return self._lifecycle.log_tail(run_id, lines)

    def stored_log(self, run_id: str) -> str:
        return self._lifecycle.stored_log(run_id)

    # ------------------------------------------------------------------ the workflow
    def before_save(self) -> None:
        self._flow.housekeeping()
        if self.svc.drafting is not None and self.st.tickets:
            self.svc.drafting.sync(self.cid, self.st.tickets)   # stage states follow tickets

    @property
    def drafting(self):
        """The drafting workspace's link (legion_orch.drafting.link), or None."""
        return self.svc.drafting

    async def reopen_stage(self, stage: str, reason: str = "") -> ActionResult:
        """Reopen an accepted stage (03 § 6): a replan adds a new instance of its drafting ticket
        (``explore.2``) – with a fresh sign-off – before the change's next unfinished group; later
        stages freeze until it is signed again. Refused once delivery has started (D1)."""
        from ...drafting import DraftError
        from ..tickets import Status as S
        from ..tickets import stale
        from ..tickets.rules import Replan
        link = self.svc.drafting
        if link is None:
            raise WorkflowError("drafting isn't set up")
        st = link.store._stage(self.cid, stage)
        if st["state"] != "accepted":
            raise DraftError("stage_readonly", f"Only an accepted stage can be reopened; the "
                                               f"{stage} stage is {st['state'].replace('_', ' ')}.")
        t = self.tickets.t
        under = [x for x in t.values() if x.parent == "delivery"] if "delivery" in t else []
        while under:
            if any(x.status != S.PENDING for x in under):
                raise DraftError("delivery_started", "Delivery has started: start a new change "
                                                     "to change this.")
            under = [x for x in t.values() if x.parent in {u.id for u in under}]
        root = self.tickets.root
        group = next((i for i, g in enumerate(root.subtasks)
                      if any(t[m].status not in (S.PASSED, S.CANCELLED) for m in g)),
                     len(root.subtasks))
        add = stale.renewal(t, t[st["ticket_id"]], root.id, group, set(t),
                            findings=[reason] if reason else [])
        async with self.lock:
            link.freeze_after(self.cid, stage)
            self.event("drafting", f"the {stage} stage reopened: {add.ticket.id}"
                       + (f" ({reason})" if reason else ""), add.ticket.id)
            self.save()
        try:
            await self._flow.runner.replan_when_quiet(Replan(add=[add]))
        except Exception:
            async with self.lock:
                link.unfreeze_after(self.cid, stage)
                self.save()
            raise
        return ActionResult(note=f"{stage}: reopened as {add.ticket.id}", status=None)

    async def drafting_turn(self, stage: str, reasons: str) -> bool | None:
        """A drafting turn of the stage's agent (03 § 4): whether it ended cleanly; None when
        the stage's ticket isn't held in ``drafting`` (nothing to do)."""
        link = self.svc.drafting
        st = link.store._stage(self.cid, stage) if link is not None else None
        x = self.tickets.t.get(st["ticket_id"]) if st and st["ticket_id"] else None
        if x is None or x.status != "drafting" or st["state"] != "drafting":
            return None
        role = x.type.split(":", 1)[1]
        return await self._agent_runner.drafting_turn(x.id, role, stage, st["mode"] or "explore",
                                                      reasons)

    async def finalise_stage(self, stage: str) -> ActionResult:
        """The user finalised a drafting stage: it freezes, and its ticket's publish run starts
        (03 § 2, 06 § Publishing)."""
        from ...drafting import DraftError
        from ..tickets import Status
        link = self.svc.drafting
        if link is None:
            raise WorkflowError("drafting isn't set up")
        async with self.lock:
            tid = link.finalisable(self.cid, stage)
            t = self.tickets.t.get(tid)
            if t is None or t.status != Status.DRAFTING:
                # the drafts say drafting but the ticket is elsewhere (e.g. its publish run
                # reported BLOCKED and waits on a human): nothing to release (M7, invoice)
                link.unfreeze(self.cid, stage)
                raise DraftError("stage_readonly", f"The {stage} stage can't be finalised: its "
                                 f"ticket is {t.status if t else 'gone'}.")
            self.save()
        try:
            role = self.tickets.t[tid].type.split(":", 1)[1]
            async with self._agent_runner.turn_lock(tid, role):   # after any drafting turn
                await self._flow.runner.finalise(tid)
        except Exception:
            async with self.lock:
                link.unfreeze(self.cid, stage)
                self.save()
            raise
        t = self.tickets.t.get(tid)
        return ActionResult(note=f"{stage}: finalised", status=str(t.status) if t else None)

    @property
    def workflow(self) -> TicketFlow:
        """The change's workflow: its tickets and their runner (read by the API)."""
        return self._flow
