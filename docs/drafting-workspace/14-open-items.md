# 14 — Open items

## Confirmed against Legion's code (1 Dec 2026)

These were checked against `mr-miles/orchestrator` at `842e559`. The results are written into 03, 04 and
05.

| # | Item | Finding | Where |
|---|------|---------|-------|
| 1 | Provider profile paths | `legion-mcp` can take a second endpoint on the same host:port (OpenShell only forbids sharing with a different protocol). The gateway **allowlists tool names**, so the drafting tools must be listed (`${DRAFTING_TOOLS}`). | 03 § 4 |
| 2 | Attempt accounting | A normal run that ends without a report is prompted again (`ask_again`), then failed, and the failure is an attempt. Consult runs are exempt. A ready ticket starts a normal run at once (`StartWork`), and a failed `rework` criterion starts another. | 03 § 2, § 4 |
| 3 | Resumed turn with MCP | Legion's **consult** already resumes in place with MCP, never reports and isn't an attempt. Drafting turns are a consult variant: full built-in tools, two MCP servers, able to start fresh, empty final message allowed. | 03 § 4 |
| 4 | `signer: requester` | No requester is recorded today. Add `requester` to `POST /api/changes` and to `Change`; an H-0 action is accepted only from that name. `approver` is self-declared, so this is a record, not a control (R2). | 03 § 1, § 8 |
| 5 | `selection.json` shape | JSON with ids at `selected[].id` (`F-n`). `item_ref` and `covers` gain `ids` (a JSONPath subset) for JSON documents. | 04, `examples/schemas/intent.json` |
| 6 | `spec.md` sections | `plan-format` defines `spec.md` only as "the overview tying them together". The proposed sections (05) don't conflict with it. **But** it says delta specs hold "current behaviour, the change, **contracts**, and the acceptance criteria", and our delta-spec schema had no Contracts section. | D2 |
| 7 | Stale rules | `stale:` works only when a sign-off moves an output's pointer to a **different version**, inside a replan. Then every finished ticket that consumed it, and whose type is `redo`, gets a new instance (`<id>.<n>`), and the replan waits until nothing is `ACTIVE`. A passed ticket is closed and its sandbox retired, so Reopen must itself be a replan. | 03 § 1, § 6; D1 |
| — | Not on the list | Legion already has an A2A `ask_human`: free text, answered by a decision owner, with the agent waiting on an in-memory task. It's kept for other roles; drafting uses the Interview instead. | 03 § 4 |

## Decisions taken from these findings

- **D1**: Reopen is allowed only until delivery starts; after that, a change of intent is a new change (03 § 6, 06).
- **D2**: Every delta spec has a required **Contracts** section in the new `technical` format, written by the agent and commentable by the user. `spec.md` sections follow the `architect-planner` soul (04, 05, `examples/schemas/spec.json`).

## Fresh-eyes review (1 Dec 2026)

23 findings, all applied. R1–R3 are in the decision log.

| # | Finding | Fix | Where |
|---|---------|-----|-------|
| B1 | Legion starts unattended runs (attempts) on drafting tickets; rejections rerun them | the drafting hold: ticket status `drafting`, released by Finalise (R1) | 03 § 2 |
| B2 | Reopen has no mechanism: a passed ticket is closed | Reopen is a controller replan adding `<id>.<n>`; stage → current ticket mapping; token scoping; drafts carry over | 03 § 6, 06 |
| B3 | Stage states incomplete; a publish could stick in `publishing`; the skill said BLOCKED on a refused write | one state table for every Legion outcome; `frozen` state; `needs_review` a flag; refused publish → `FAILED` | 06 § Stage states, skill § 9 |
| M1 | Other agents can't reach another stage's interview; "answering reopens" bypassed the user | feedback documents in the store, stage relaunched (R3) | 03 § 7, 08 |
| M2 | `block_add` in the spec stage hits an accepted document; nothing creates or requires delta specs | the component syncs delta-spec drafts with live requirements; `has_doc` rule; spec-stage requirement changes go back as feedback | 06, 04, 05, 07 |
| M3 | Reference checks on whole documents can deadlock edits | references checked in the written sections; elsewhere `ref_stale` (complete-level) | 04, 06 |
| M4 | The resolver read the latest published version, not the signed one | resolve through the signed pointers | 04 |
| M5 | The agent could write answers; could drop the user's items silently | interview only through question tools; per-actor fields; `needs_user_confirmation` + `confirmed_by` on removing the user's content | 06, 07 |
| M6 | Nothing checked the published text equals the render | render hashes recorded; publish-render guard at report | 03 § 5, 06 |
| M7 | No real identity behind `approver` | Legion's trust model stated (R2) | 03 § 8, 11 |
| M8 | Agree could accept a recommendation the user never saw | answers and Agree carry the question's hash | 08, 11 |
| M9 | Wake triggers under-specified | `/interview/leave`, 2-minute maximum wait, coalescing rules, `agent_seen_rev` moves on `finished` | 08, 10, 11 |
| M10 | Locks shared across tabs | locks held per tab (`client_id`); release needs it | 06, 11 |
| M11 | No tool for JSON drafts | a JSON document is one `content` section validated with its JSON Schema | 06, 07 |
| M12 | SSE replay is new infrastructure; wrong sign-off route | scoped as new; `<epoch>:<seq>` ids; route corrected | 11 |
| M13 | 03's change list incomplete | `RoleHandler`, G-DR4's real location, empty final message, `Answerer.live`, group/child ids, stale merge, G-W4 | 03 § 2, § 4, § 10 |
| M14 | Schema changes to existing drafts undefined | `schema_sha` per draft; migration at stage open, Reopen and Finalise | 06 |
| M15 | Examples broke T1/T2 | examples rewritten: every intent fact traced to the goal or an answer; one grounded recommendation | `examples/` |
| m1 | Section order vs Deferred | `after_repeat` | 04, 05 |
| m2 | Plan said only linked questions block Finalise | every question of the stage, as 06 and 08 | 13 |
| m3 | Store checked completeness only with `completeness` rules | any complete-level rule | 04 |
| m4 | Per-stage `interview.json` and cross-stage `depends_on`; per-question validation; `confirm` values; `other_text` | `referenced` in the published file; `$defs/question`; yes/no; `other_text` only with `other`, `note` for added words | 05, 08, schema |
| m5 | Actor id and `hash`/`hashes` naming | `user:<name>` / `{kind, id}`; `hashes` everywhere | 06, 07, 11, skill |
| m6 | Play-back not invalidated; included in Agree all; H-0 wording | play-back goes stale on any change, has no recommendation, never in Agree all; "Waiting for your sign-off" | 08, 09 |
| P1–P3 | Plan ordering and missing milestones | plan reworked | 13 |

## Built (Dec 2026)

M1–M6 are built on local branches of the orchestrator clone (`feat/drafting-m1-schema` …
`feat/drafting-m6-history`), each part committed with the whole suite passing (unit,
scenario, e2e and acceptance). Where the build had to differ from this spec, it says why:

| # | Where | What the build does | Why |
|---|-------|---------------------|-----|
| B-1 | 13 M1 | The rule files stayed in `examples/schemas/` until M4 bound them | `legion-orch check` refuses schema files nothing references |
| B-2 | 03 § 5, skill § 9, 07 | A refused `docs_write` in a publish run: post it with `progress()` and end the turn | Legion's reports are only `DONE` or `BLOCKED`; there is no `FAILED` |
| B-3 | 08 (Q65) | `assets/skills/grilling.md`: frontmatter trimmed to `description`; licence in `assets/third_party/` | Legion's skill loader allows only `description`, and only `.md` files in `skills/` |
| B-4 | 03 § 6 | The reopened ticket (`explore.2`) is added under the change's root, before its next unfinished group, not under the passed `intent` group | Legion never adds tickets under a passed ticket |
| B-5 | 03 § 6 | Without a replan's changed version (or when the later stage was still drafting), nothing is redone: the later stage thaws with `needs_review` | the stale rules redo only passed tickets |
| B-6 | 03 § 5 | G-PR1 runs for every drafting ticket's report, in the engine, not per role | one place; every drafting role needs it |
| B-7 | 04 | A publish run's own documents resolve before the signed ones (a layered resolver) | the overview's `has_doc` needs the delta specs written moments earlier in the same run |
| B-8 | 06 | A stage being reopened carries `reopening` until its new ticket opens | otherwise the later stages thawed at once |
| B-9 | 03 § 7 | Feedback after delivery has started is refused rather than escalated | intake and the planner have finished by then; nothing raises it |
| B-10 | 13 | M4 landed in four parts: drafting-side pieces; the intent stage; requirements and spec; turns, gateway, Reopen, feedback relaunch, attention | each part green on its own |
| B-11 | tests | The scenario harness drafts and finalises requirements and spec as they open (as person and agent would), so existing tests read as before; rework tests now assert the R1 semantics (a fresh count, feedback) | 159 tests drive the default workflow |
| B-12 | acceptance | The design-review acceptance criteria were updated where this spec decided otherwise: G-DR4 retired (QR2d), intake and planner skills gained `drafting-protocol` and `grilling`; the default workflow's golden files regenerated for the intent group | decided behaviour, not regressions |

| B-13 | 11 | Extra read routes for the UI: `GET …/sections/{section}/editor` (the section's rule and its editor value), `GET …/stages/{stage}/check` (Finalise blockers) and `GET /api/drafts` (Workloads → Drafts) | the UI needs them and the tools already compute them |
| B-14 | 12 | The browser's drafting types are written by hand in `frontend/src/lib/drafts.ts`, not generated by `gen_types.py` | the drafting routes return the tools' dicts; there are no pydantic models to generate from |
| B-15 | 12 | The editor value for list items and table cells is the same ProseMirror inline JSON as prose; a mark markdown can't hold where it was put (`0**:**`) is dropped, keeping the words | found by the round-trip property tests; never leaves stray `*` on screen |
| B-16 | 11 | `turn_state`: `waking`, `finished` and `failed` come from the wake scheduler, `started` and `progress` from Legion's run (the agent's first MCP call, its `progress()`) | Legion has no turn-state feed of its own |
| B-17 | 11 | Leaving the page posts `/interview/leave` with `fetch(…, {keepalive})`, not `navigator.sendBeacon` | a beacon can't carry the operator token header |
| B-18 | 09 | Panels have fixed widths (not resizable or remembered); links are entered through a prompt; "Used by" backlinks and word-level change highlights wait for M6 (a section the agent just changed is tinted) | scope: M5's acceptance is about entering and navigating, M6 owns highlights |
| B-19 | 13 M5 | The UI is checked with component tests (happy-dom, Testing Library) and TipTap paste tests, not in a browser | no browser could be installed in the build environment; the non-technical tester run is still to do |
| B-20 | 10 § Undo | **Undo turn** keeps what the agent *said* (activity lines, comment replies, feedback it raised) and the interview document its first question created; feedback points the turn marked dealt with open again | messages aren't content; reopening the points keeps Finalise honest |
| B-21 | 10 | New record kinds: `block_restored` (a removed block back, by undo), `question_reopened`, `question_restored`, `comment_reopened`, `feedback_reopened`; undo records carry `undo_of`; `block_retired` also records the block's author | undo needs a record for each reversal, and a restored block keeps who wrote it |
| B-22 | 10 § Undo | Undoing a list edit brings its removed item ids back (taking them off the retired list) and retires the ids it takes away; a restored item counts as written by the person who undid | the ids stay unique; undo is the only way a retired id returns, as for blocks |
| B-23 | 11 | Extra routes: `GET …/history/groups` (grouped, with summaries, word diffs and whether each undo applies now), `GET …/turns/{turn}/summary`, `GET …/docs/{doc}/highlights`, `GET …/seen` (bookmarks and unread), `GET …/docs/{doc}/backlinks`; `/api/drafts?viewer=` adds `unread`; a finished `turn_state` carries its `summary` | the server already holds what the UI needs; the browser computes no diffs or summaries |
| B-24 | 10 § Highlights | Word diffs are of the display text (ids, emphasis, links and table rulers without their markdown), computed by the controller; a document's first look starts the bookmark with nothing highlighted | the person never sees markdown (09); highlighting a whole first draft helps nobody |
| B-25 | 10 § Published activity | In `activity.md` an agent turn is one line of phrases, the person's changes one line each; of the stage's own events only Finalise is listed; the "sent back" reason comes from the stage record's `reason` | close to the example; per-section collapsing is for turns |
| B-26 | 09 | "Used by" backlinks (deferred by B-18) are built: an intent item lists the requirements citing it, a requirement links its delta spec; acceptance criteria appear wherever a schema field references scenarios with `item_ref` | computed from `item_ref` fields, so every schema gets them |

M7 (scripted agent sessions) is built and has run (15 § Results). It is **not accepted**: two
of five sessions completed, and clinic scored 3 on `no_assumptions` and `facts_kept`. The six bugs
it found are fixed. The Q63 outcome waits on the owner's call about one escaping case. The
interview harness has not been re-run against the round-2 skill or this review's additions.

| # | Where | What the build does | Why |
|---|-------|---------------------|-----|
| B-27 | 05 § Feedback | Feedback points escape tag-like text (`\<x>`) and image syntax outside code spans | a critic's finding naming `<shift_id>` was refused as HTML and lost (M7) |
| B-28 | 07, 06 | The drafted `tickets` document is checked against each ticket's role work schema (G-P1) on write and at Finalise | otherwise G-P1 refuses it only after the stage froze (M7) |
| B-29 | 11 | Finalise answers `stage_readonly` when the stage's ticket isn't drafting | it answered 500 (M7) |

## Confirm while building

8. **Markdown round-trip.** The rich editor's serialiser must produce exactly the canonical
   markdown the validator expects. Golden tests per section format (12).
9. **Hold transitions in the rules engine.** `tickets/rules.py` is pure; the `drafting` status,
   its exits and the attempt reset need property tests alongside the existing ones, including a
   replan arriving while a ticket is held.
10. **Untested skill changes.** The round-2 skill changes and this review's additions (feedback,
    `confirmed_by`, the play-back going stale) haven't been through the interview harness yet.

## Later versions

- Research sub-agents with read-only web access and a Research document (Q41).
- A CLI with file input for the agent, if the scripted sessions call for it (Q63).
- Authenticated identity, a real H-0 control, and more than one human per workspace with
  per-viewer presence (Q6, R2).
- A graph view of the intent → requirements → delta specs chain.
