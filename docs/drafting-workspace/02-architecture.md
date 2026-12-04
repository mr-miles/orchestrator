# 02 — Architecture

The workspace is a **drafting component inside the Legion controller** (Q43): its own Python
package, tables, tools and routes, separated cleanly from the rest of the controller, but running in
the same process and sharing its configuration, identity, schema registry and listeners. The UI
is part of Legion's existing frontend (Q50, Q64).

## Components

```
┌──────────────────────────── Browser (Legion UI: React, shadcn, SSE) ───────────────────────────┐
│ Left menu: Workloads › Drafts         Change view › Drafts tab                                  │
│   stage stepper · document panel (schema-restricted editors, locks) · Interview · comments ·    │
│   activity feed                                                                                │
└───────────────┬────────────────────────────────────────────────────────────────────────────────┘
                │ REST /api/changes/<id>/drafts/*  +  SSE (11)
┌───────────────▼──────────────────────── Legion controller (Python) ───────────────────────────┐
│  legion_orch/drafting/  (new)                         existing Legion                           │
│  ┌──────────────────────────────┐   wake(reason)    ┌───────────────────────────────────────┐  │
│  │ Draft store (state.db draft_*)│ ────────────────▶ │ Engine: tickets, runs, DraftingTurns   │  │
│  │ Locks & focus (memory)        │ ◀──────────────── │ (new turn type), sign-offs, attention  │  │
│  │ Validator glue ───────────────┼──▶ SchemaRegistry │ turn state                              │  │
│  │ Change log & activity         │   (extended, 04)  │ Document store (published record)      │  │
│  │ Drafting tools ──── /drafting/mcp                 │ MCP /mcp (docs_*, report, progress)    │  │
│  │ REST + events ───── /api/…/drafts                 │ OpenShell sandboxes, gateway, identity │  │
│  └──────────────────────────────┘                    └───────────────────────────────────────┘  │
└───────────────▲────────────────────────────────────────────▲───────────────────────────────────┘
                │ /drafting/mcp                              │ /mcp, git
        ┌───────┴────────────────────────────────────────────┴───────┐
        │ OpenShell sandbox: Claude Code (explorer / intake / planner) │
        │ skills: drafting-protocol, grilling · repo checkout (read)   │
        └──────────────────────────────────────────────────────────────┘
```

## Responsibilities

**Drafting component (new, `legion_orch/drafting/`)**
- Owns drafts: documents, sections, ids, locks, focus, comments, the change log (06, 10).
- Validates every write at the valid level using the shared schema registry, and computes
  completeness and progress (04, 06).
- Serves the drafting tools to agents (07) and the same operations to the browser (11).
- Decides **when** to wake an agent (triggers, debounce, coalescing) and asks the engine to do it.
- Renders the files to publish (`publish_render`) and records their hashes for the
  publish-render guard.
- Keeps each stage's state and current ticket in step with Legion (06 § Stage states), syncs
  delta-spec drafts with the requirements, and migrates drafts when a schema changes.
- Writes feedback documents and relaunches the stage they concern (03 § 7).

**Legion engine (existing, extended; 03)**
- Owns sandboxes, sessions and turns (Q49): the drafting hold (new ticket status `drafting`, 03
  § 2), drafting turns (new, not attempts), the publish run (the attempt), the stop/grace period,
  and Reopen as a replan (03 § 6).
- Reports turn state (`waking/started/progress/finished/failed`) back to the drafting component.
- Runs guards, sign-offs (H-0 new, H-1, critique, H-E1) and the rest of the workflow unchanged.

**Document store (existing)**
- The published record. Immutable versions, validated valid+complete on every write to a
  published path (04). Never edited directly from the workspace.

**Agent (Claude Code in OpenShell)**
- Interviews (grilling), drafts, answers comments and publishes, entirely through tools. Its
  built-in tools are available for facts (reading the repository) (Q23).

**Browser**
- Renders the workspace; holds no source of truth. A reconnect gets a fresh snapshot followed by
  deltas (11).

## Key flows

**A. The user answers questions.** Each answer is saved at once (REST). The drafting component
debounces for about 30 s, or wakes immediately on "That's all for now" or when the user leaves the
Interview. It calls `engine.drafting.wake(ticket, reason="4 answers")`. The engine resumes the
agent's session in its sandbox. The agent calls `draft_overview`, works the answers into
sections (`section_set` / `section_edit`, `question_incorporated`), asks the next frontier
(`questions_ask`) and ends its turn. Each write emits a `doc_changed` event, so the user watches
the document fill in.

**B. The user edits a section while the agent works.** Opening the editor takes the soft lock. The
agent's next write to that section gets `section_locked` and it works elsewhere. The user's save
is recorded with `actor: user`, and the change is in `since_last_turn` at the agent's next wake.

**C. A comment.** It's stored at once and wakes the agent. The agent replies (`comment_reply`),
makes a clear fix, or raises an Interview question and links it in its reply.

**D. Finalise.** The stage is complete and the play-back agreed, so the user presses Finalise.
The stage is frozen, the hold is released, and the publish run goes: `publish_render` →
`docs_write` × n → `report(DONE)`. Legion's guards, including the check that each file is
exactly what was rendered, and the sign-off follow. If accepted, the workflow continues. If
rejected, the reason is stored as feedback and the stage goes back to drafting, without using an
attempt; its agent is woken to deal with it.

**F. Feedback on an earlier stage.** While drafting requirements, intake finds a gap in the
intent. It calls `feedback_raise`. The feedback goes into the store; the controller reopens the
intent as a replan (a new ticket `explore.2`) and freezes the requirements. The explorer is woken
fresh, asks the user, and the intent is finalised and signed again. If it changed, intake is
redone on its existing drafts.

**E. Reload or restart.** The browser gets a snapshot. Locks are lost on a controller restart and
re-acquired by any open editor. Turns in progress follow Legion's restart rules.

## Concurrency

- Writes are serialised per change, with one transaction per tool call or REST save.
- One drafting turn at a time per ticket. Wakes that arrive during a turn are coalesced into one
  next turn.
- The three stages of a change are sequential. Only the stage in `drafting` accepts writes;
  reopening an earlier stage freezes the later ones and flags them for review (06).
