# 03 — Legion integration

This replaces the original stdin/stdout agent protocol. Legion already runs Claude Code in
OpenShell sandboxes (`claude -p --resume … --mcp-config … --output-format stream-json`), keeps a
sandbox per ticket, stops it between rounds and resumes the session (Q9, Q24). **Legion owns the
sandboxes and the turns** (Q49); the drafting component asks it to wake an agent and gets turn
state back. This document lists every point where Legion changes.

Source references are to `github.com/mr-miles/orchestrator` (`WORKFLOW.md`, `assets/`,
`legion_orch/`), checked at `842e559`.

## 1. Workflow: every change starts with an intent

Every workflow gains an `intent` stage before `requirements` (QR2a). In the default workflow:

```yaml
stale:                                 # merged into the existing block (provision, oracle: redo)
  controller:provision: redo
  agent:oracle: redo
  agent:intake: redo                   # new
  agent:planner: redo                  # new

skeleton:
  id: change
  subtasks:
    - id: workspace
      type: "controller:sync"
    - id: intent                       # new grouping ticket
      subtasks:
        - id: explore                  # the drafting ticket; ids must differ from the group's
          type: "agent:explorer"
          goal: "the intent: a structured version of the change description"
          criteria:
            - id: H-0
              type: "human:signoff"
              signs: [intent]
              signer: requester         # new: the person who drafted it, not a decision owner
    - id: requirements
      subtasks:
        - id: intake
          type: "agent:intake"
          inputs: [intent]              # new
          criteria:
            - {id: H-1, type: "human:signoff", signs: [requirements, risk], applies: tier}
    - id: plan
      subtasks:
        - id: design
          type: "agent:planner"
          inputs: [intent, requirements, risk]
          criteria:
            - {id: critique, type: "agent:critic"}
            - {id: H-E1, type: "human:signoff", signs: [spec, specs, oracle, environment, tickets]}
        # provision, scaffold … unchanged
    # delivery, evaluate, release unchanged
```

- **H-0** is signed by the change's **requester** (Q57). That needs a `signer` key on sign-off
  criteria (default: decision owners, as now). H-1 and H-E1 stay with decision owners.
  `POST /api/changes` takes only `goal`, `workspace` and `workflow` today: add `requester` to the
  start request and to the `Change` record (`control/change.json`). An H-0 action is accepted only
  when its `approver` equals the change's `requester`. Under Legion's trust model this is a
  consistency check, not a security control (§ 8, R2).
- **The goal** stays the user's first description, as the record of where the change started.
  The intent's Summary becomes the change's displayed description (QI4).
- **Design review**: the selection feeds the goal, and the intent cites the selected findings in
  its `sources` section. The intent's completeness rule ("every selected finding is in Sources")
  **replaces G-DR4**, which lives in `workflow/roles/intake.py` and `workflow/guards/design.py`
  (QR2d). Requirements cite only the intent.
- **Stale rules**: `agent:intake` and `agent:planner` become `redo` (above). Legion's stale
  mechanism (`tickets/stale.py`) fires when a sign-off moves an output's pointer to a **different
  version**, inside a replan. Reopen is that replan (§ 6).

## 2. The drafting hold (R1)

Legion starts work on a ticket as soon as it is ready (`StartWork`, `tickets/rules.py`). That is
a normal run, and a normal run is an **attempt**. Every failed criterion with severity `rework`
starts another (`model.py`: "an attempt"), and a ticket has three (`limit: 3`). Drafting tickets
must not run like that: there's no one to answer, and a sign-off rejection would republish
without the user.

**New ticket status `drafting`.** A ticket whose type is a drafting role (`agent:explorer`,
`agent:intake`, `agent:planner`) goes to `drafting` instead of `working` when it becomes ready.

| Rule | Behaviour |
|------|-----------|
| entering `drafting` | no `StartWork`. The drafting component opens the stage (06) and drives **drafting turns** (§ 4), which are never attempts |
| `drafting` is not in `ACTIVE` | a replan doesn't wait for a ticket in `drafting` |
| **Finalise** | `drafting → working` with `StartWork`: the **publish run**, which is the attempt (§ 5) |
| publish run fails, attempts left | Legion's normal retry: another publish run. The render is the same, so this covers system errors and copying slips |
| publish run fails, attempts used up | back to `drafting`, **attempt count reset**; the stage gets a plain-language note (06 § Stage states). A system error also raises Legion's usual operator attention item |
| a sign-off (`human:signoff`) or the critic fails | back to `drafting`, **not an attempt**; the rejection becomes feedback (§ 7) and the stage's agent is woken |
| a criterion passes | as now |

So only a publish that fails Legion's checks uses an attempt. Rejections can repeat as often as
the people involved need; each one goes back to the user, not to an unattended rerun. Legion's
`repeated` rule (the same findings twice) doesn't apply to drafting tickets, because every round
goes back through the user.

**Finalise waits for the current drafting turn.** `Answerer.live` ignores consults, so nothing
in Legion stops a normal run from starting while a drafting turn is still in the sandbox. The
drafting component therefore only releases the hold when no drafting turn is running for the
ticket: Finalise during a turn sets the stage to `publishing` at once (writes are refused) and
releases the hold when the turn ends.

## 3. Roles, skills and prompts

| Role | Change |
|------|--------|
| `explorer` (new) | soul `intent-interviewer`; skills `harness-contract`, `docstore-protocol`, `attestation-format`, `drafting-protocol` (new), `grilling` (new), `blocked-protocol`; `outputs: [intent]`; `git: none`; `repo: true` (it reads the repository for facts). Needs a `RoleHandler` in `workflow/roles/explorer.py` (role guards: the publish-render guard, § 5) |
| `intake` | adds `drafting-protocol` and `grilling`; the prompt works from the published intent; **remove "a question with a safe default is written resolved — assumed"**. Nothing is assumed (Q3, Q37). Its questions go to its own stage's Interview; problems with the intent go back as feedback (§ 7). G-DR4 removed from its `RoleHandler` |
| `planner` | adds `drafting-protocol` and `grilling`; drafts `spec` and `specs/REQ-n` with the user; writes `oracle`, `environment` and `tickets` itself (Q57, Q59). Problems with the intent or requirements go back as feedback |
| `critic` | unchanged. It isn't a drafting role. A `REWORK` verdict becomes feedback for the spec stage (§ 7) |

New skills, copied into `assets/skills/` from this bundle's `skills/` folder (08 § Agent-facing guidance):
- `drafting-protocol` (`skills/drafting-protocol.md`, ours): reading first, one section per call,
  questions, locks and conflicts, comments, feedback, publishing with `publish_render` +
  `docs_write` + `report`, and every refusal. Its benchmark is
  `reference/claude-docs-editing-guide.md` (Q66).
- `grilling` (`skills/grilling.md`): the upstream mattpocock skill **verbatim**, pinned at commit
  `7739eae`, MIT (`skills/grilling.LICENSE` ships beside it) (Q65).

Built-in Claude Code tools stay available where useful: file, shell, and later web (Q23). Web
access for research sub-agents comes in a later version, as read-only requests (Q41).

## 4. MCP, network and drafting turns

### MCP and network

- `AgentRuns._mcp_json()` writes one server today (`legion`, `alwaysLoad: true`). For drafting
  roles it writes two: `legion` (`/mcp`) and `drafting` (`/drafting/mcp`, 07), both `type: http`,
  `alwaysLoad: true`, with no credentials; the gateway injects the bearer.
- Both are on the agent listener (`server.agent_host:mcp_port`). The `legion-mcp` provider profile
  (`policies/legion-mcp-profile.template.yaml`) gets a **second `endpoints` entry**: same host and
  port, `path: /drafting/mcp`, `protocol: mcp`. OpenShell forbids sharing a host:port only with a
  *different* protocol, so this is allowed. Its `tools/call` rule must allowlist the drafting tool
  names: the gateway rejects any tool not listed (`${MCP_TOOLS}` today), so add a
  `${DRAFTING_TOOLS}` placeholder, filled from the tool registry at sandbox creation.
- **Token scope.** The token is ticket-scoped, as now. The drafting server maps each stage to its
  **current ticket** (`DraftStage.ticket_id`, 06), which changes when a replan adds a new instance
  (`explore.2`). A call is accepted only if the token's ticket is the current ticket of the stage
  it writes to and its role is a drafting role. A superseded ticket's token gets `stale_ticket`.
  The one cross-stage write is `feedback_raise` (§ 7), which targets an earlier stage.
- The sandbox network policy is otherwise unchanged: the model provider plus Legion's endpoints
  (Q10). No web access in v1.

### Drafting turns

Legion already has the turn type drafting needs, almost: the **consult** (`AgentRuns.consult`,
`services/agent_runs.py`). A consult is a run record of its own (`run.consult`). It resumes the
ticket agent's session **in place** in its kept sandbox, has its MCP tools, never reports, is
**not an attempt** (`ask_again_after` returns at once for consults), runs one at a time per agent
(`Answerer.lock`), and the sandbox is stopped once idle (`suspend_when_idle`).

**Drafting turn = a consult variant** (`run.drafting = True`):

| Consult today | Drafting turn |
|---------------|---------------|
| only the Skill tool plus MCP (`tools=False`) | the full built-in tools (Q23), for reading the repository |
| `legion` MCP only | `legion` + `drafting` MCP |
| an agent that hasn't started can't be consulted (`NoAgent`); only the resolver starts fresh | the **first** wake of a ticket in `drafting` starts its agent fresh in a new sandbox, with its rendered assignment as the prompt |
| `_consult_turn` treats an empty final message as a failure | an empty final message is normal: everything the user sees goes through the tools. A turn fails only on a run error |

```python
class DraftingTurns:
    async def wake(self, change_id: str, ticket_id: str, reason: WakeReason) -> None: ...
    # every drafting turn (the first included) is a consult-style run: never an attempt
    # one turn at a time per ticket (Answerer.lock); wakes during a turn are queued and
    # coalesced into a single next turn (08 § When answers reach the agent)
    # refused unless the ticket is in status `drafting`
```

**Triggers** are decided by the drafting component (08 § When answers reach the agent): answers
(debounced), leaving the Interview, "That's all for now", a comment, *Ask the agent about this*, a
mode switch, feedback (§ 7), a stage opening. Plain section edits by the user do **not** wake the
agent; they reach it with the next wake.

**Sleeping**: after a drafting turn the sandbox is handed to `suspend_when_idle` after a 2-minute
grace period, so a quick follow-up answer doesn't pay for a restart. The session is resumed next
time (Q24). If it can't be resumed, a fresh run starts from the drafts (the interview and the
notes hold the state), as with any Legion restart.

**A failed drafting turn** (run error, sandbox failure) is retried once after 30 s with the same
reasons. If that fails too, the agent status shows "Something went wrong" and the next trigger
tries again; nothing the user did is lost, because `agent_seen_rev` only moves on `finished`
(10).

**Legion's existing `ask_human`, and why it isn't used here.** Agents can already ask a decision
owner a free-text question through the change's A2A orchestrator card (`AgentQuestion`,
`/api/changes/<id>/questions`). The agent **waits** on an in-memory A2A task, and the question is
withdrawn if the sandbox goes or the controller restarts. Drafting needs questions that are
durable, structured (choices, a recommendation, links to sections), answered by the requester
rather than a decision owner, and that don't keep a sandbox running (Q9, Q13, Q36). So the
Interview replaces `ask_human` for drafting roles, and `ask_human` stays as it is for every other
role.

### Wake message

The turn's prompt is short; details come from `draft_overview`:

```text
Drafting turn for stage {{stage}} (mode: {{mode}}) of change {{change_id}}.
Why you were woken: {{reasons}}   # e.g. "4 answers; comment c-12 on Outcomes", "feedback on this stage from H-1"
Since your last turn: {{summary}}  # deterministic, from change records (10)
Call draft_overview first. Post everything the user should see through the drafting tools.
End your turn when you have nothing more to do until the user responds.
```

### Turn state back to the drafting component

Legion already parses the agent's `stream-json` output and `progress` calls. For each drafting
turn it publishes `waking`, `started`, `progress(text)`, `finished` and `failed(reason)`. The
drafting component turns these into the activity feed and "agent working" indicators (Q60). Raw
agent text is never shown to the user.

## 5. Publish run and sign-off

1. Finalise freezes the stage (`publishing`) and releases the hold (§ 2). Legion starts the
   ticket's normal run, resuming its session, with the prompt `publish` (06 § Publishing).
2. The agent calls `publish_render`, writes each file with `docs_write` (with `base_version` when
   the path already exists), runs `report(dry_run=true)`, then reports `DONE` attesting the
   stage's outputs.
3. **Publish-render guard (new, in the drafting roles' `RoleHandler`).** `publish_render` records
   the sha256 of every file it renders. At report, every attested version's content hash must
   equal its rendered hash, and every rendered file must be attested. Otherwise the report is
   refused: "the published file differs from the draft". So the user signs exactly what they
   finalised.
4. Legion's other guards run, and the store re-checks valid+complete (04). The **G-W4** write
   quota counts the supporting files: a publish writes the stage's outputs plus about six
   supporting files, well inside `max_docs_per_run` (200).
5. The sign-off (H-0 / H-1 / critique then H-E1) waits. **Accepted**: the stage becomes
   `accepted` and the workflow continues as normal (Q44). **Rejected**: back to `drafting` (§ 2)
   with the reason as feedback (§ 7).

The full mapping from Legion outcomes to stage states is in 06 § Stage states.

A `BLOCKED` report from a drafting agent is only for real blockers outside the user's power
(e.g. the repository is unreadable). Anything the user can decide is an Interview question
(Q36, Q54). A refused `docs_write` during a publish is **not** a blocker. Legion's reports are only `DONE`
or `BLOCKED`, so the agent posts the refusal with `progress()` and ends its turn without
reporting: the run fails, and once its attempts are used up the stage goes back to drafting with
the reason (06).

## 6. Reopen is a replan (B2, D1)

Once a stage's sign-off passes, its ticket is `passed`: closed, nothing is ever added under it,
and its sandbox is retired. So **Reopen**, whether the user presses it or feedback asks for it
(§ 7), is a **replan** made by the controller:

1. **Refused once delivery has started** (D1): any ticket under the `delivery` group has left
   `pending`. After that, a change of intent is a new change (`delivery_started`).
2. The replan adds a new instance of the stage's drafting ticket (`stale.next_id`: `explore.2`,
   `intake.2`, `design.2`) with the same type, inputs and sign-off. It enters `drafting` (§ 2).
3. Legion's replan pause applies: it waits until nothing is `ACTIVE`. Later stages' drafting
   tickets are in `drafting`, which isn't active, so the pause is short. While the earlier stage
   is open, later stages are frozen (06).
4. The drafting component points the stage at the new ticket (`DraftStage.ticket_id`); the old
   ticket's token is refused from then on. The **drafts carry over** unchanged: they are the
   state. The new ticket's first wake starts a fresh session in a new sandbox, from the drafts,
   the interview and the notes.
5. When the new instance is signed with a **different version**, the stale rules give
   `intake` / `design` new instances (`redo`). Each enters `drafting` on its existing drafts, and
   its agent is woken with reason `upstream_changed` and the list of changed items.
6. A Reopen that ends with the same version re-signed (nothing changed) triggers no redo: the
   later stages simply unfreeze.

## 7. Feedback from other agents and sign-offs (R3)

Intake, the planner, the critic and the people signing off all find things an earlier or the
current stage got wrong. **Their output is captured in the document store** as a `feedback`
document (05), and **the stage it concerns is relaunched**: its agent reads the feedback, reopens
the interview with questions for the user where needed, and adjusts the document.

| Source | How it's written | Target |
|--------|------------------|--------|
| intake or planner, during their own drafting | `feedback_raise(stage, points)` (07); the drafting component writes `tickets/<own ticket>/feedback/<n>.md` | an **earlier** stage (an accepted one) |
| critic `REWORK` | the controller writes a feedback document listing the critique's findings, each citing it | the spec stage |
| sign-off rejection (H-0, H-1, H-E1) | the controller writes the approver's reason as a feedback document | the rejected stage |

Then the controller relaunches the target:
- **The target is in `drafting`** (a rejection or critique just sent it back): wake its agent
  with reason `feedback`.
- **The target is accepted** (intake found a gap in the intent): Reopen it as a replan (§ 6),
  subject to D1, and wake its new ticket with reason `feedback`. The raising stage freezes. The
  user sees an activity line and an attention item: "The requirements agent found something to
  settle in the intent: Gap in S-2. The intent is open again."
- After delivery has started, feedback on an accepted stage can't reopen it. The controller
  instead escalates the raising ticket to the operator as `blocked`, as Legion does today.

The relaunched agent reads each point (`draft_overview` lists open feedback). It fixes what it can
from facts, asks the user about anything that needs a decision (`raised_by: {kind: <source>, ref:
<feedback path>}`), and marks each point addressed (`feedback_addressed`). The stage isn't
complete until every feedback point against it is addressed (06). An agent raises feedback only
when the fix would change an accepted document; if its own stage can settle it, it asks in its
own interview.

## 8. Identity (R2)

v1 keeps **Legion's existing trust model**: one trusted person runs the deployment (Q6). Legion
has no authenticated users. `approver` on actions is a name the client sends (the UI keeps it in
`localStorage('approver')`), the operator token is optional and shared, and reads are open. So:

- the requester, H-0's `signer`, and `actor.id` on change records all use that same declared
  name. They are records of who acted, not access control;
- the drafting UI adds no login of its own;
- authenticated identity, and with it a real H-0 control and more than one human per workspace,
  is a later version (14).

## 9. Attention and notifications

Legion's attention function gains items for drafts: "N questions waiting for you", "Agent replied
to your comment", "Ready to finalise", "Waiting for sign-off", "Sent back: <reason>", "Reopened by
feedback". They drive the Drafts menu badge (09) and `notify:` (ntfy/webhook) as for other
attention items.

## 10. Summary of Legion changes

| Area | Change |
|------|--------|
| `assets/workflows/*.yaml` | `intent` group with `explore` (`agent:explorer`) and H-0 in every workflow; `intake.inputs: [intent]`; `stale:` gains `agent:intake: redo`, `agent:planner: redo`, merged with the existing entries |
| sign-off criteria, change record | new `signer: requester`; `requester` on `POST /api/changes` and `Change` |
| `tickets/model.py`, `tickets/rules.py` | status `drafting` (not in `ACTIVE`); no `StartWork` on entering it; Finalise releases it; failed sign-off or critic on a drafting ticket returns it to `drafting` without an attempt; attempts reset when exhausted publish runs return it; no `repeated` rule for drafting tickets |
| replans | Reopen as a controller replan adding `<id>.<n>` (§ 6); refused once delivery has started |
| `assets/roles.yaml`, `workflow/roles/` | `explorer` role and `RoleHandler`; `drafting-protocol` and `grilling` on intake and planner; G-DR4 removed from `roles/intake.py` and `guards/design.py`; the publish-render guard for drafting roles |
| `assets/prompts/` | new `explorer.md`; `intake.md` without "assumed"; `planner.md` drafting with the user; a `publish` prompt for publish runs |
| `assets/skills/` | `drafting-protocol.md`, `grilling.md` (+ licence) |
| `assets/schemas/` | extended rule format (04); new `intent`, `interview`, `feedback`, `spec`; stricter `requirements`, `delta-spec` (05); bindings |
| `store/schemas.py` | valid/complete levels, `sections`, `repeat`, `item_id`, `item_ref`, `covers`, `has_doc`; a resolver over the **signed pointers** (04) |
| engine | `DraftingTurns`: a consult variant (`run.drafting`): full tools, both MCP servers, may start fresh, empty final message allowed, never an attempt; wake queue; grace period before `suspend_when_idle` |
| server | `/drafting/mcp` on the agent listener; `/api/changes/<id>/drafts/*` REST; drafting events on the change stream, with new event ids and replay (11) |
| `policies/legion-mcp-profile.template.yaml` | second endpoint `/drafting/mcp` with a `${DRAFTING_TOOLS}` allowlist |
| `AgentRuns._mcp_json` | `drafting` server added for drafting roles |
| new package | `legion_orch/drafting/`: store, validator glue, tools, REST, events, feedback (06, 07, 10) |
| attention | draft attention items (§ 9) |
