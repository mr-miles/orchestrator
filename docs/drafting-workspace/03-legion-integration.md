# 03 — Legion integration

This replaces the original stdin/stdout agent protocol. Legion already runs Claude Code in
OpenShell sandboxes (`claude -p --resume … --mcp-config … --output-format stream-json`), keeps a
sandbox per ticket, stops it between rounds and resumes the session (Q9, Q24). **Legion owns the
sandboxes and the turns** (Q49); the drafting component asks it to wake an agent and gets turn
state back. This document lists every point where Legion changes.

Source references are to `github.com/mr-miles/orchestrator` (`WORKFLOW.md`, `assets/`,
`legion_orch/`).

## 1. Workflow: every change starts with an intent

Every workflow gains an `intent` stage before `requirements` (QR2a). In the default workflow:

```yaml
skeleton:
  id: change
  subtasks:
    - id: workspace
      type: "controller:sync"
    - id: intent                       # new
      subtasks:
        - id: intent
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
  criteria (default: decision owners, as now). H-1 and H-E1 stay with decision owners. Legion
  doesn't record who started a change today: `POST /api/changes` takes only `goal`, `workspace` and
  `workflow`. Add `requester` to the start request and to the `Change` record (`control/change.json`),
  using the same identity convention as `approver` on actions. An H-0 action is accepted only
  when its `approver` equals the change's `requester`.
- **The goal** stays the user's first description, as the record of where the change started.
  The intent's Summary becomes the change's displayed description (QI4).
- **Design review**: the selection feeds the goal, and the intent cites the selected findings in
  its `sources` section. The intent's completeness rule ("every selected finding is in Sources")
  **replaces G-DR4** (QR2d). Requirements cite only the intent.
- **Stale rules**: add `stale: {agent:intake: redo, agent:planner: redo}`. Legion's stale mechanism
  (`tickets/stale.py`) fires when a sign-off moves an output to a **different version**. So a
  reopened, republished intent signed again at H-0 redoes intake, and the new requirements signed
  at H-1 redo the design. The workflow pauses until nothing else is active, as for any revision.
  **Reopen is allowed only until delivery starts** (D1): after that, a change of intent is a new
  change, because redoing the design would replan builds that may already be committed.

## 2. Roles, skills and prompts

| Role | Change |
|------|--------|
| `explorer` (new) | soul `intent-interviewer`; skills `harness-contract`, `docstore-protocol`, `attestation-format`, `drafting-protocol` (new), `grilling` (new), `blocked-protocol`; `outputs: [intent]`; `git: none`; `repo: true` (it reads the repository for facts) |
| `intake` | adds `drafting-protocol` and `grilling`; the prompt works from the published intent; **remove "a question with a safe default is written resolved — assumed"**. Nothing is assumed (Q3, Q37). The intake's questions go to the Interview |
| `planner` | adds `drafting-protocol` and `grilling`; drafts `spec` and `specs/REQ-n` with the user; writes `oracle`, `environment` and `tickets` itself (Q57, Q59) |
| `critic` | unchanged; a `REWORK` verdict's findings reach the planner, which fixes them or raises Interview questions |

New skills, copied into `assets/skills/` from this bundle's `skills/` folder (08 § Agent-facing guidance):
- `drafting-protocol` (`skills/drafting-protocol.md`, ours): reading first, one section per call,
  questions, locks and conflicts, comments, publishing with `publish_render` + `docs_write` +
  `report`, and every refusal. Its benchmark is `reference/claude-docs-editing-guide.md` (Q66).
- `grilling` (`skills/grilling.md`): the upstream mattpocock skill **verbatim**, pinned at commit
  `7739eae`, MIT (`skills/grilling.LICENSE` ships beside it) (Q65).

Built-in Claude Code tools stay available where useful: file, shell, and later web (Q23). Web
access for research sub-agents comes in a later version, as read-only requests (Q41).

## 3. MCP and network

- `AgentRuns._mcp_json()` writes one server today (`legion`, `alwaysLoad: true`). For drafting
  roles it writes two: `legion` (`/mcp`) and `drafting` (`/drafting/mcp`, 07), both `type: http`,
  `alwaysLoad: true`, with no credentials; the gateway injects the bearer.
- Both are on the agent listener (`server.agent_host:mcp_port`). The `legion-mcp` provider profile
  (`policies/legion-mcp-profile.template.yaml`) gets a **second `endpoints` entry**: same host and
  port, `path: /drafting/mcp`, `protocol: mcp`. OpenShell forbids sharing a host:port only with a
  *different* protocol, so this is allowed. Its `tools/call` rule must allowlist the drafting tool
  names: the gateway rejects any tool not listed (`${MCP_TOOLS}` today), so add a
  `${DRAFTING_TOOLS}` placeholder.
- The token's scope is the same. The drafting server checks that the token's ticket is the
  stage's drafting ticket and that its role is a drafting role.
- The sandbox network policy is otherwise unchanged: the model provider plus Legion's endpoints
  (Q10). No web access in v1.

## 4. Drafting turns

Legion already has the turn type drafting needs, almost: the **consult** (`AgentRuns.consult`,
`services/agent_runs.py`). A consult is a run record of its own (`run.consult`). It resumes the
ticket agent's session **in place** in its kept sandbox, has its MCP tools, never reports, is
**not an attempt** (`ask_again_after` returns at once for consults), runs one at a time per agent
(`Answerer.lock`), and the sandbox is stopped once idle (`suspend_when_idle`). A2A messages to a
stopped agent use it today.

A normal run is not suitable: when it ends without a report, Legion prompts it again
(`ask_again`), then fails it ("finished without an accepted report"), and that failure is an
attempt.

**Drafting turn = a consult variant** (`run.drafting = True`) with three differences:

| Consult today | Drafting turn |
|---------------|---------------|
| only the Skill tool plus MCP (`tools=False`) | the full built-in tools (Q23), for reading the repository |
| `legion` MCP only | `legion` + `drafting` MCP |
| an agent that hasn't started can't be consulted (`NoAgent`); only the resolver starts fresh | the **first** wake of a stage ticket starts its agent fresh in a new sandbox, with its rendered assignment as the prompt |

```python
class DraftingTurns:
    async def wake(self, change_id: str, ticket_id: str, reason: WakeReason) -> None: ...
    # every drafting turn (the first included) is a consult-style run: never an attempt
    # one turn at a time per ticket (Answerer.lock); wakes during a turn are queued and
    # coalesced into a single next turn
    # the publish turn (§ 5) is the ticket's normal run: the attempt
```

**Triggers** (Q9, Q21, Q16): answers after about 30 s with no new answer, leaving the Interview, or
"That's all for now"; a new comment; the user pressing *Ask the agent about this*; switching the
stage mode; a sign-off rejection; Finalise (a *publish* turn, below). Plain section edits by the
user do **not** wake the agent; they reach it with the next wake.

**Sleeping**: after a drafting turn the sandbox is handed to `suspend_when_idle`, after a
2-minute grace period, so a quick follow-up answer doesn't pay for a restart. The session is
resumed next time (Q24). If the session can't be resumed, a fresh run starts from the drafts (the
interview and the notes hold the state), as with any Legion restart.

**Legion's existing `ask_human`, and why it isn't used here.** Agents can already ask a decision
owner a free-text question through the change's A2A orchestrator card (`AgentQuestion`,
`/api/changes/<id>/questions`). The agent **waits** on an in-memory A2A task, and the question is
withdrawn if the sandbox goes or the controller restarts. Drafting needs questions that are
durable, structured (choices, a recommendation, dependencies, links to sections), answered by the
requester rather than a decision owner, and that don't keep a sandbox running (Q9, Q13, Q36). So
the Interview replaces `ask_human` for drafting roles, and `ask_human` stays as it is for every
other role.

### Wake message

The turn's prompt is short; details come from `draft_overview`:

```text
Drafting turn for stage {{stage}} (mode: {{mode}}) of change {{change_id}}.
Why you were woken: {{reason}}   # e.g. "4 answers", "comment c-12 on Outcomes", "H-1 rejected"
Since your last turn: {{summary}}  # deterministic, from change records (10)
Call draft_overview first. Post everything the user should see through the drafting tools.
End your turn when you have nothing more to do until the user responds.
```

### Turn state back to the drafting component

Legion already parses the agent's `stream-json` output and `progress` calls. It publishes for each
drafting turn: `waking`, `started`, `progress(text)`, `finished`, `failed(reason)`. The drafting component turns
these into the activity feed and "agent working" indicators (Q60). Raw agent text is never shown
to the user.

## 5. Publish turn and sign-off

1. Finalise freezes the stage and wakes the agent with reason `publish` (06 § Publishing).
2. That turn is the ticket's **attempt**. The agent calls `publish_render`, writes each file with
   `docs_write` (base_version on later attempts), runs `report(dry_run=true)`, then reports `DONE`
   attesting the stage's outputs.
3. Legion's guards run, and the store re-checks valid+complete (04). Then the sign-off
   (H-0/H-1/critique+H-E1) is waiting.
4. **Accepted**: the stage becomes `accepted` and the workflow continues as normal (Q44): intake
   after H-0, planner after H-1, provision etc. after H-E1.
5. **Rejected**: Legion reworks the ticket as now. The drafting component turns the rejection reason
   into an Interview question (`raised_by: {kind: signoff, ref: H-1}`), returns the stage to `drafting`, and
   wakes the agent.

A `BLOCKED` report from a drafting agent is only for real blockers outside the user's power
(e.g. the repository is unreadable). Anything the user can decide is an Interview question
(Q36, Q54).

## 6. Attention and notifications

Legion's attention function gains items for drafts: "N questions waiting for you", "Agent replied
to your comment", "Ready to finalise", "Waiting for sign-off". They drive the Drafts menu badge
(09) and `notify:` (ntfy/webhook) as for other attention items.

## 7. Summary of Legion changes

| Area | Change |
|------|--------|
| `assets/workflows/*.yaml` | `intent` stage with `agent:explorer` and H-0 in every workflow; `intake.inputs: [intent]` |
| sign-off criteria, change record | new `signer: requester`; `requester` on `POST /api/changes` and `Change` |
| `assets/roles.yaml` | `explorer` role; `drafting-protocol` and `grilling` skills on intake and planner |
| `assets/prompts/` | new `explorer.md`; `intake.md` without "assumed"; `planner.md` drafting with the user |
| `assets/skills/` | `drafting-protocol.md`, `grilling.md` |
| `assets/schemas/` | extended rule format (04); new `intent`, `interview`; stricter `requirements`, `delta-spec` (05); bindings for `intent.md`, `supporting/*` |
| `store/schemas.py` | valid/complete levels, `sections`, `repeat`, `item_id`, `item_ref`, `covers`, cross-document resolver (04) |
| design-review workflow | G-DR4 retired; coverage via the intent's `sources` |
| engine | `DraftingTurns`: a consult variant (`run.drafting`): full tools, both MCP servers, may start fresh, never an attempt; wake queue; grace period before `suspend_when_idle` |
| server | `/drafting/mcp` on the agent listener; `/api/changes/<id>/drafts/*` REST and SSE (11) |
| `policies/legion-mcp-profile.template.yaml` | second endpoint `/drafting/mcp` with a `${DRAFTING_TOOLS}` allowlist |
| `AgentRuns._mcp_json` | `drafting` server added for drafting roles |
| new package | `legion_orch/drafting/`: store, validator glue, tools, REST, events (06, 07, 10) |
| attention | draft attention items |
