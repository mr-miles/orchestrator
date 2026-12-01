# 13 — Implementation plan

Each milestone ends in something runnable and tested inside Legion, and **existing tests stay
green at every milestone**. Until M4 lands, build against Legion's `sandbox.runner: local` and a
**scripted agent**: a script that makes drafting tool calls from a JSONL file, in the style of
`examples/drafting-session.example.jsonl`.

The order follows the dependencies: the validator before the store, the interview before
Finalise (Finalise needs the play-back), and the strict schemas bound only when the intent stage
and the G-DR4 retirement land with them.

## M1 — Schema format and validator

- Extend `legion_orch/store/schemas.py` with the 04 format: `title`, `sections` (prose, list,
  table, choice, **technical**), `author`, `after_repeat`, `item_id`, `item_ref` (with `ids`,
  `note`, `note_ids`), `repeat`, `completeness` (`covers`, `has_doc`, `when: doc_exists`), the two
  levels, validation of the written sections only, and `ref_stale`. Legacy keys still work.
- Parse with `markdown-it-py` (+ tables); issues are structured, with plain-language messages.
- The resolver interface, with the store's implementation over the **signed pointers** (04).
- The rule files stay in `docs/drafting-workspace/examples/schemas/` until M4. Legion's asset
  check (`legion-orch check`) refuses schema files that no binding or role references, so they
  can't sit in `assets/schemas/` unbound. The tests load them into a registry over Legion's
  assets, with the stricter `requirements` and `delta-spec` replacing the loose ones. M4 moves them
  into `assets/schemas/` and binds them in one change.

**Accept when:**
- unit tests cover every issue code in 04
- the `examples/` documents validate, and mutated copies fail with the expected codes
- deleting a cited AC is accepted and leaves `ref_stale` on the citing section
- the store's resolver ignores an unsigned later version
- `assets/`, `legion-orch check` and the existing tests are unaffected.

## M2 — Drafting store, tools and locks

- `legion_orch/drafting/` package: `draft_*` tables, `DraftStage` with its states (06),
  sections derived from schemas, JSON documents as one `content` section, guards (`if_hash`,
  find-and-replace), id assignment and retirement, per-item authorship, `needs_user_confirmation`
  and `confirmed_by`, soft locks per tab and focus, the change log (10), completeness and
  progress (06).
- `schema_sha` per draft and migration (06 § Schema versions).
- The `/drafting/mcp` server with the document, section, notes and comment tools from 07. Mount it
  on the agent listener; access checked against the stage's current ticket and the token's role.
- REST endpoints for the same operations (11). Events come in M5.

**Accept when:**
- every tool and error code has a test
- an agent write to a user-locked section fails with `section_locked`; a second tab can't take,
  renew or release the first tab's lock
- locks expire after 2 minutes without renewal
- ids are never reused after retirement
- removing an item the user wrote needs `confirmed_by` a settled yes
- all-or-nothing holds under concurrent calls (single writer per change)
- a restart keeps drafts and drops locks
- a schema change migrates a draft at stage open as 06 describes.

## M3 — Interview

- The `interview` draft (one question per section, validated against `$defs/question`), the
  `question_*` tools, statuses, question hashes, `depends_on` as optional context (08, T3).
- User actions: answer, agree, agree-all-remaining (with hashes), not sure, out of scope, change
  answer, leave, done for now.
- `question_incorporated` removes section links; completeness counts open and unincorporated
  links.
- The play-back: no recommendation, never in Agree all, withdrawn or invalidated by a later
  section change.
- The wake scheduler as a pure unit: debounce, 2-minute maximum, immediate triggers, coalescing
  (08). It emits wake requests; M4 connects them to Legion.
- `questions.md`, `supporting/interview.json` (with `referenced`) and `supporting/decisions.md`
  renderers.

**Accept when:**
- every question of a stage must be settled or out of scope before the stage is complete (06, 08)
- an answer or Agree with an old hash gets `conflict`
- agree-all-remaining records each listed question as agreed, and skips the play-back
- a section change after the play-back invalidates it
- the scheduler's timing rules have unit tests, including a user answering every 25 s.

## M4 — Legion integration

- **Workflow:** the `intent` group with `explore` (`agent:explorer`) and **H-0** in `default.yaml`
  and `design-review.yaml`; `intake.inputs: [intent]`; the `stale:` entries merged.
- **Requester and signer:** `requester` on `POST /api/changes` and `Change`; `signer: requester`
  on sign-off criteria.
- **The drafting hold** (03 § 2): ticket status `drafting`, no `StartWork` on entering it,
  Finalise releases it, rejections and critic rework return to it without an attempt, the
  attempt reset, no `repeated` rule.
- **Drafting turns** (03 § 4): the consult variant, the first wake starting fresh, empty final
  message allowed, the wake scheduler connected, turn state reported, failed-turn retry,
  `agent_seen_rev` advancing on `finished`.
- **MCP and gateway:** `_mcp_json` writes the `drafting` server for drafting roles; the second
  endpoint and `${DRAFTING_TOOLS}` in the `legion-mcp` profile.
- **Roles:** the `explorer` role, `RoleHandler`, soul and prompt; the `publish` prompt; the
  intake and planner prompt changes; the skills installed.
- **Publish:** `publish_render` with render hashes and dependency order, the publish-render
  guard, every row of the stage-state table (06), restart reconciliation.
- **Reopen as a replan** (03 § 6) with D1's `delivery_started` refusal; the stage → ticket
  mapping and `stale_ticket`; frozen later stages; `upstream_changed` wakes.
- **Feedback** (03 § 7): `feedback_raise`, `feedback_list`, `feedback_addressed`; the controller's
  feedback documents for critic rework and rejections; relaunching the target stage.
- **Delta-spec sync** at spec-stage start and return.
- **Bindings and G-DR4:** move the new rule files into `assets/schemas/`, bind them (05), pass
  the `SignedResolver` on every store write of a bound structured document, and retire G-DR4 (`roles/intake.py`,
  `guards/design.py`) in the same change, so the stricter requirements schema arrives together
  with the intent it cites and the design-review coverage check moves into the intent.
- **Attention items** (03 § 9).

**Accept when:**
- the existing e2e tests pass, updated for the intent stage
- a scenario test drives a change from goal to H-E1 with scripted agents; the intent is signed at
  H-0 by the requester only; requirements cite intent ids and pass coverage
- no normal run starts on a ticket in `drafting`
- a rejection at H-1 returns the stage to drafting without using an attempt, and the next
  Finalise publishes version 2
- a publish whose written content differs from the render is refused
- feedback from intake reopens the intent as `explore.2`, freezes requirements, and after
  re-signing with changes intake is redone on its drafts
- Reopen is refused once delivery has started
- the design-review e2e passes with the coverage check moved, and a missing finding blocks the
  intent's Finalise with a plain-language message
- the agent's sandbox is stopped between turns and resumed with its session.

## M5 — Events and UI

- **SSE** on the change stream (11): event ids `<epoch>:<seq>`, `Last-Event-ID`, the replay
  ring, `drafts_snapshot`, every drafting event. The existing snapshot events stay as they are.
- The Drafts entry in the Workloads menu and the Drafts tab per change (Q64).
- Document panel: sections in schema order, empty-state guidance, progress bars, linked open
  questions under sections, id and reference chips, stale references, navigation history.
- Editors restricted to each format (12), the per-tab lock lifecycle, and "View theirs / Keep
  mine".
- Interview view (Open now / Settled; T3; feedback cards; the play-back), comment rail on
  selected text, activity feed, stage header (states, mode, Finalise, Reopen, sign-off state).

**Accept when:**
- a non-technical tester takes a small idea from goal to a published intent without help, never
  seeing markdown syntax, ids they must type, or raw errors
- every linked document is one click away and one click back
- invalid content can't be entered (paste tests included)
- a reconnect after a controller restart gets a snapshot, not a broken replay.

## M6 — Activity, history and undo (10)

- Highlights since last seen, the activity feed, history per document and section, undo of a change
  or a turn, restoring an older version.
- `supporting/activity.md` generated at publish.

**Accept when:**
- after an agent turn the user can see exactly what changed
- undoing an agent turn is all-or-nothing and refused when a later user edit is in the way
- the published activity history matches the change log.

## M7 — Scripted agent sessions (decides Q63)

- Extend the interview harness used on 1 Dec 2026 (intent stage, fake drafting server) to the
  real controller: a **fake user** that answers questions (agree, change, not sure),
  edits sections while the real agent is working, comments, rejects at sign-off and triggers
  feedback.
- Runs against the real `explorer`/`intake`/`planner` agents. Records tool errors, retries,
  escaping mistakes and turns per stage, using Legion's per-run digests, and the judge scores
  from the harness (no assumptions, facts kept, problem not solution).

**Accept when:** five varied sessions complete, the judge's no-assumption and facts-kept scores
are at least 4 in each, and the threshold for long-content or escaping trouble (set before the
runs) isn't crossed. If it is, add a thin CLI over the drafting API with file input (Q63).
Otherwise record "MCP only" in the decision log.

## Test strategy

- **Unit** (`pytest -m unit`): validator, id rules, guards, locks, completeness, wake scheduler,
  hold transitions (property tests over `tickets/rules.py`), renderers, migration.
- **Scenario** (`-m scenario`): changes driven through the engine with scripted agents, including
  lock contention, user-wins conflicts, rejection and reopen, feedback across stages, and a
  restart mid-publish.
- **E2E** (`-m e2e`): the real controller over HTTP and MCP with scripted agents, like the
  existing e2e test.
- **Frontend** (`bun test`): editors can't produce invalid content, plus a property test that the
  markdown round trip is identity (12), stream resync, and lock renewal.
- **Agent quality** (M7): run on demand, not in CI. Results go into `control/digests/`.
