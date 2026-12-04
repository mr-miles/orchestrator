# 01 — Product brief

## Who it's for

A **non-technical person** with an idea for a change: a product, a service, a process. They need
it turned into documents that Legion can deliver from. They should never see JSON, file paths,
schema names or markdown syntax.

## The experience

The user starts a change in Legion by describing their idea in a sentence or two. A **drafting
workspace** opens in the change's Drafts tab. They work through three stages with an agent:

1. **Intent**: a structured version of their description (what, why, who, outcomes,
   scenarios, scope, success measures). This is problem definition, not solution design: the
   agent asks only what the person knows, and keeps every fact they state.
2. **Requirements**: numbered requirements, each tracing back to the intent.
3. **Spec**: an overview plus one delta spec per requirement, with acceptance criteria tracing
   back to the intent's scenarios.

At each stage the user chooses to **explore**, with the agent asking questions (grilling) and the
document forming from the answers, or to have the agent **draft first** and then adjust. They can
switch at any time. Either way, the agent **asks rather than assumes**: anything it doesn't know
appears as a question linked from the section it affects, with a recommended answer only where
something the user said supports one.

The documents render beside the questions as they form. The user can edit any section in an
editor that only allows what the schema permits, comment on any text, and see what the agent is
working on right now. When a stage is complete they press **Finalise**. The documents are published
into Legion, signed off, and the workflow continues. If a sign-off, the reviewing critic or a later
stage finds a problem, the stage comes back to them with the feedback, and the agent asks about it.

## Principles

1. **Ask, don't assume.** Every gap is a question; the user's answers and edits are authoritative.
2. **Show the work as it happens.** Drafts are readable at every moment, with visible progress.
3. **Structure without jargon.** The schema is enforced invisibly. Invalid input simply can't
   be entered, and incompleteness shows as plain progress.
4. **Never lose the user's work.** Locks keep the agent out of what the user is editing, the
   user wins conflicts, and every change can be undone.
5. **Navigation is cheap.** Intent ↔ requirements ↔ delta specs is one click each way.
6. **One schema, everywhere.** Drafts and published documents are validated by the same rules.

## v1 scope

- Drafting workspace in Legion's shell: a Drafts menu entry and a Drafts tab (09).
- Three stages, explore or draft-first mode, Finalise and Reopen (06).
- Interview with recommendations, explicit Agree, Agree with all remaining, and Not sure (08).
- Schema-restricted editors for prose, lists with ids, tables, choices and reference pickers (09).
- Section soft locks and "agent is writing here" (06).
- Comments on selected text that wake the agent (08).
- Activity feed, change highlights, history and undo (10).
- Extended schema format with valid/complete levels and the intent, requirements and
  delta-spec schemas (04, 05).
- Legion integration: explorer role, H-0, the drafting hold, drafting turns, publish, Reopen,
  feedback between stages (03).

## Non-goals for v1

- More than one human per workspace (Q6). Per-viewer bookmarks keep this possible later.
- Research sub-agents with web access (Q41); they come in a later version.
- Hand-editing JSON documents (`risk`, `oracle`, `environment`, `tickets`); they are read-only
  with comments (Q59).
- A raw markdown editing mode (Q8).
- A CLI for the agent (Q63: the scripted sessions showed it isn't needed).

## Success looks like

- A first-time non-technical user takes an idea to an accepted intent and requirements without
  help, and never sees a raw validation error, id-less reference, file path or JSON.
- No user edit is ever overwritten by the agent.
- Nothing in a published document comes from an assumption the user didn't see. Every gap was a
  question.
- Every requirement traces to the intent, and every intent outcome and scenario is covered or
  consciously deferred.
