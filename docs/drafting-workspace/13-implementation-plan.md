# 13 — Implementation plan

Each milestone ends in something runnable and tested inside Legion. Until M3 lands, build against
Legion's `sandbox.runner: local` and a **scripted agent**: a script that makes drafting tool calls
from a JSONL file, in the style of `examples/drafting-session.example.jsonl`.

## M1 — Schema format and validator

- Extend `legion_orch/store/schemas.py` with the 04 format: `title`, `sections` (prose, list,
  table, choice), `item_id`, `item_ref`, `repeat`, `completeness`/`covers`, and the two levels.
  Legacy keys still work.
- Parse with `markdown-it-py` (+ tables); issues are structured, with plain-language messages.
- A resolver interface for cross-document rules: one over drafts, one over the store's latest
  published documents.
- Ship `assets/schemas/intent.json`, `requirements.json` (replacing the loose one) and
  `delta-spec.json` (extended), from `examples/schemas/`. Add `interview.json` (JSON Schema).
  Bind them in `bindings.yaml`, together with `tickets/*/supporting/*`.

**Accept when:**
- unit tests cover every issue code in 04
- the `examples/` documents validate, and mutated copies fail with the expected codes
- the store refuses an incomplete published `requirements.md` and accepts a complete one
- existing schemas and e2e tests are unaffected.

## M2 — Drafting store, tools and locks

- `legion_orch/drafting/` package: `draft_*` tables, sections derived from schemas, guards
  (`if_hash`, find-and-replace), id assignment and retirement, soft locks and focus, the change
  log (10), completeness and progress (06).
- The `/drafting/mcp` server with every tool in 07. Mount it on the agent listener; access limited
  to drafting roles by the token's role claim.
- REST endpoints and SSE events from 11 for user actions.

**Accept when:**
- every tool and error code has a test
- an agent write to a user-locked section fails with `section_locked`
- locks expire after 2 minutes without renewal
- ids are never reused after retirement
- all-or-nothing holds under concurrent calls (single writer per change)
- a restart keeps drafts and drops locks.

## M3 — Legion integration

- Workflow: an `intent` stage before `requirements` in `default.yaml` and `design-review.yaml`, with
  the new role `explorer` (soul, prompt, skills) and criterion **H-0** (`human:signoff`, signed by
  the exploring user).
- Drafting turns (03): a resumed-session turn **with** both MCP servers, triggered by the drafting
  component (answers debounced about 30 s, leaving the Interview, "That's all for now", new
  comments or replies). Turns are serialised per agent, and queued input is delivered on the next
  turn. Turn state is reported as `turn_state` events.
- The publish turn: `publish_render` → `docs_write` → `report(dry_run)` → `report`. On failure the
  stage returns to drafting with a plain-language note.
- `intake` and `planner` prompts: work from the published intent and requirements. In draft-first
  mode they draft first and ask about gaps; they never write "assumed" answers.
- Questions from intake, the planner or the critic arrive as Interview questions (Q54), not as
  BLOCKED to the operator inbox.

**Accept when:**
- a scenario test drives a change from goal to H-E1 with scripted agents
- the intent is signed at H-0
- requirements cite intent ids and pass coverage
- a rejection at H-1 reopens the requirements draft, and the next Finalise publishes version 2
- the agent's sandbox is stopped between turns and resumed with its session.

## M4 — Interview

- `interview` draft document (one question per section), `questions_ask` and related tools, the
  statuses, with `depends_on` as optional context (08, T3).
- User actions: answer, agree, agree-all-remaining, not sure, out of scope.
- `question_incorporated` removes section links. Completeness counts open and unincorporated links.
- `questions.md` and `supporting/decisions.md` are generated at publish.
- The verbatim `grilling` skill and `drafting-protocol` installed, and the explore and draft-first behaviour in the
  `explorer`, `intake` and `planner` prompts.

**Accept when:**
- in a scripted session, every section is written only from answered questions or the user's own
  edits (a checker compares the content against the answers and the goal)
- unanswered questions block Finalise only when a section links to them
- agree-all-remaining records each question as agreed.

## M5 — UI

- The Drafts entry in the Workloads menu and the Drafts tab per change (Q64).
- Document panel: sections in schema order, empty-state guidance, progress bars, linked open
  questions under sections, id and reference chips, navigation history.
- Editors restricted to each format (12), the lock lifecycle, and "View theirs / Keep mine".
- Interview view (Open now / Settled; T3), comment rail on selected text, activity feed,
  stage header (mode, Finalise, Reopen, sign-off state).

**Accept when:**
- a non-technical tester takes a small idea from goal to a published intent without help, never
  seeing markdown syntax, ids they must type, or raw errors
- every linked document is one click away and one click back
- invalid content can't be entered (paste tests included).

## M6 — Activity, history and undo (10)

- Highlights since last seen, the activity feed, history per document and section, undo of a change
  or a turn, restoring an older version.
- `supporting/activity.md` generated at publish.

**Accept when:**
- after an agent turn the user can see exactly what changed
- undoing an agent turn is all-or-nothing and refused when a later user edit is in the way
- the published activity history matches the change log.

## M7 — Design-review and retiring G-DR4

- The intent's `sources` section (`item_ref` → `selection`) with a `covers` rule over selected
  findings (QR2d).
- Remove G-DR4. Requirements cite only intent ids.

**Accept when:** the design-review e2e passes with the coverage check moved, and a missing
finding blocks the intent's Finalise with a plain-language message.

## M8 — Scripted agent sessions (decides Q63)

- A **fake user**: a script that answers questions (agree, change, not sure), edits sections while
  the real agent is working, comments, and reopens stages.
- Runs against the real `explorer`/`intake`/`planner` agents. Records tool errors, retries, escaping
  mistakes and turns per stage, using Legion's per-run digests.

**Accept when:** five varied sessions complete. If the agent shows long-content or escaping trouble
(the threshold is set before the runs), add a thin CLI over the drafting API with file input (Q63).
Otherwise record "MCP only" in the decision log.

## Test strategy

- **Unit** (`pytest -m unit`): validator, id rules, guards, locks, completeness, debounce, renderers.
- **Scenario** (`-m scenario`): changes driven through the engine with scripted agents, including
  lock contention, user-wins conflicts, rejection and reopen, and questions from later stages.
- **E2E** (`-m e2e`): the real controller over HTTP and MCP with scripted agents, like the
  existing e2e test.
- **Frontend** (`bun test`): editors can't produce invalid content, plus a property test that the
  markdown round trip is identity (12), stream resync, and lock renewal.
- **Agent quality** (M8): run on demand, not in CI. Results go into `control/digests/`.
