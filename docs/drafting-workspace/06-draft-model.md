# 06 — Draft model

Drafts live in the **drafting component** inside the Legion controller (Q43), in its own tables in
Legion's `state.db`. Legion's document store is the **published record** and is never edited
directly; every acceptance publishes a new version into it (Q35, Q45, Q58).

## Stages and documents

Every change goes **goal → intent → requirements → spec** (Q46, QR2a). One drafting workspace
holds all stages of a change (Q56).

| Stage | Legion ticket (first instance) | Draft documents | Who edits | Sign-off |
|-------|--------------------------------|-----------------|-----------|----------|
| `intent` | `explore` (new, in group `intent`) | `intent` | user + agent | **H-0**, the requester |
| `requirements` | `intake` | `requirements`; `risk` (read-only to the user) | user + agent | H-1, decision owner (when the tier applies it) |
| `spec` | `design` | `spec`, `specs/REQ-n` (one per live requirement); `oracle`, `environment`, `tickets` (read-only to the user) | user + agent | critique, then H-E1, decision owner |
| all | — | `interview`, `notes` | `interview`: agent asks, user answers; `notes`: agent | published as supporting documents |

Read-only documents (`risk`, `oracle`, `environment`, `tickets`) can be commented on; the agent
changes them (Q59, Q40). The user never hand-edits JSON.

Each stage has a **mode**, `explore` or `draft_first`, chosen when the stage opens and switchable at
any time (Q55). The mode only changes how the agent behaves (08); the model is the same.

**Delta specs follow the requirements.** When the spec stage opens, and each time it returns to
drafting, the drafting component syncs `specs/REQ-n` with the **live** requirements of the signed
requirements version: it creates an empty draft for each requirement that has none, and
tombstones the draft of each retired requirement (restored, content intact, if the requirement
comes back). Requirements are read-only in the spec stage. If the planner needs a new or changed
requirement, it raises feedback on the requirements stage (03 § 7), which reopens it.

## Stage states (B3)

One table maps every Legion outcome to a stage state and what the user sees. The ticket statuses
are Legion's, plus `drafting` (03 § 2).

| State | Ticket | Writes | The user sees |
|-------|--------|--------|---------------|
| `not_started` | `pending` | refused | the stage greyed out in the stepper |
| `drafting` | `drafting` | accepted | the workspace; Finalise when complete |
| `publishing` | `drafting` (a drafting turn is finishing) or `working` (publish run) | refused, `stage_publishing` | "Publishing…" |
| `awaiting_signoff` | `checking` | refused, `stage_readonly` | "Waiting for your sign-off" (H-0) or "Waiting for sign-off by a decision owner"; for the spec stage first "Being reviewed" (critique) |
| `accepted` | `passed` | refused, `stage_readonly` | ✓, a **Reopen** button until delivery starts (D1) |
| `frozen` | `drafting` | refused, `stage_frozen` | "The intent is being revised. This stage continues when it's signed again." |

| Event | From → to | Notes |
|-------|-----------|-------|
| previous stage accepted; ticket enters `drafting` | `not_started → drafting` | the user picks the mode; the first wake starts the agent |
| Finalise (stage complete, play-back agreed) | `drafting → publishing` | the hold is released once no drafting turn runs (03 § 2) |
| publish run reports `DONE`; guards pass | `publishing → awaiting_signoff` | if no sign-off applies (tier), straight to `accepted` |
| publish run fails, attempts left | stays `publishing` | "Publishing… trying again" |
| publish run fails, attempts used up, or `docs_write` refused | `publishing → drafting` | a plain note on the Finalise bar: "Publishing didn't work: <reason>. Your drafts are unchanged." A content problem becomes an Interview question (`raised_by: publish`); a system error also alerts the operator |
| controller restart during `publishing` | stays `publishing` while Legion's restart rules retry the run | on start-up the drafting component reconciles: a `publishing` stage whose ticket is back in `drafting` (or has no run and no pending criteria) returns to `drafting` with "Publishing was interrupted. Press Finalise again." |
| critique `REWORK` | `awaiting_signoff → drafting` | not an attempt; findings arrive as feedback (03 § 7) |
| sign-off rejected | `awaiting_signoff → drafting` | not an attempt; reason arrives as feedback |
| sign-off accepted | `awaiting_signoff → accepted` | the workflow continues (Q44) |
| Reopen (user, or feedback from a later stage) | `accepted → drafting` on a new ticket instance (03 § 6) | refused with `delivery_started` once delivery is under way (D1). Every later stage that has started → `frozen` |
| the reopened stage accepted again | later stages `frozen → drafting` | if the signed version changed, on new ticket instances (stale `redo`), and their agents are woken with `upstream_changed` |

`needs_review` is not a state but a **flag** on a later stage, set while it is frozen and kept
until its agent has run a turn after the earlier stage was re-signed. The stepper shows it as
"Needs review".

## Entities

```python
class DraftWorkspace:        # one per change
    change_id: str
    rev: int                 # monotonic; +1 per applied change record (10)

class DraftStage:
    change_id: str
    stage: str               # intent | requirements | spec
    ticket_id: str           # current drafting ticket: "explore", then "explore.2" after a Reopen
    state: str               # see Stage states
    mode: str                # explore | draft_first
    needs_review: bool
    agent_seen_rev: int      # 10 § Telling the agent what changed
    render: dict | None      # during publishing: {path: sha256} from publish_render

class DraftDoc:
    change_id: str
    doc: str                 # "intent", "requirements", "specs/REQ-4", "interview", "risk", …
    stage: str
    schema: str              # bound schema name (04)
    schema_sha: str          # the rule file's sha256 when the draft was created or last migrated
    title: str
    retired_ids: list[str]   # item and block ids never to be reused
    created_rev: int; updated_rev: int
    deleted_rev: int | None  # tombstone (e.g. a delta spec whose requirement was retired)

class Section:               # the unit of editing, locking, comments and history
    doc: str
    key: str                 # "outcomes", "REQ-4.statement", "Q-12" in the interview, "content" in JSON docs
    content: str             # canonical markdown, or canonical JSON
    hash: str                # first 8 hex of sha256(normalised content)
    rev: int                 # workspace rev of its last change
    last_actor: Actor
    item_authors: dict[str, Actor]   # for id'd lists and blocks: the last author of each item

class Lock:                  # soft lock, held by one browser tab's open editor (QL1)
    doc: str; section: str
    holder: Actor            # always a user in v1
    client_id: str           # the tab
    acquired_at: datetime; expires_at: datetime

class AgentFocus:            # advisory: "agent is writing here"
    doc: str; section: str; turn_id: str; until: datetime

Actor = {"kind": "agent" | "user", "id": str, "turn_id"?: str, "call_id"?: str}
```

**Actor ids.** A user's `id` is the name Legion records as `approver` (03 § 8). Wherever an actor
is stored as one string (an answer's `by`, published files) it is `user:<id>` or `agent:<role>`,
e.g. `user:miles`, `agent:explorer`.

Sections come from the schema: fixed `sections`, plus each field of each `repeat` block. For the
interview, each question is a section (08). A **JSON document** (`risk`, `oracle`,
`environment`, `tickets`) is one section, `content`, holding the canonical JSON (two-space
indent, key order kept), validated against its JSON Schema on every write. The agent writes it
with `section_set` or `section_edit` like any other section; the result must parse and validate.

## Who may write what (M5)

| Document or field | Agent | User |
|-------------------|-------|------|
| sections of the stage's markdown documents | yes, except where the user holds the lock | yes, except `author: agent` sections |
| JSON documents | yes | no (comments only) |
| `interview` | only through the `question_*` tools: everything except `answer`, `not_sure`, `status: settled` / `out_of_scope` | only through the answer endpoints: `answer`, `not_sure`, out of scope, Change answer |
| `notes` | `notes_append` | no |
| comments | reply, resolve | start, reply, resolve |

`section_set`, `section_edit` and `section_clear` on `interview` are refused for everyone
(`use_question_tools`).

**Removing the user's content needs their say.** An agent write that removes or empties something
the user wrote last (a list item or block by `item_authors`, or a whole section by
`last_actor`) is refused with `needs_user_confirmation`. The agent asks a question linked to the
section, and once the user has answered yes it repeats the write with `confirmed_by: "Q-n"`. The
drafting component checks that the question is settled with `yes` and linked to that section.
Edits that keep the user's items and words don't need confirmation. Rewording them is shown in
the change highlights (10) and can be undone.

## Locks (QL1)

Modelled on Claude's artifact editing: whoever is working in a section is visible, and the agent
never starts work that is bound to fail.

- Opening the editor on a section **acquires a soft lock** for that user **and tab**
  (`client_id`). The tab renews it every 30 s while the editor is open; it expires **2 minutes**
  after the last renewal, or at once when the editor closes (save or cancel).
- Only the holding tab can renew or release the lock. Another tab of the same user gets
  `section_locked` and shows "You're editing this in another tab". This stops one tab releasing
  a lock another tab still relies on.
- While a section is locked, every agent write to it is refused with `section_locked`
  (holder, `expires_at`). The agent works elsewhere or asks.
- The agent marks the section it is about to write with **focus** (advisory, 60 s). The UI shows
  "Agent is writing here…". A user may still open the editor; that takes the lock and the agent's
  next write fails with `section_locked`. The user always wins.
- Locks are not durable: a controller restart drops them, and open editors re-acquire on
  reconnect.
- Version guards stay underneath (below), so a lost lock never means a lost edit.

## Version guards

- Every applied write bumps `DraftWorkspace.rev` and the section's `rev` and `hash`.
- `section_set` carries `if_hash` (the hash the writer last read; `null` = "I expect it empty").
  Mismatch → `conflict` with the current content, hash and last actor.
- `section_edit` (exact find-and-replace) needs no hash: a unique exact match is the guard; a
  missing or ambiguous match fails with the current content.
- User saves carry the hash the editor opened with. If the agent changed the section meanwhile
  (possible only before the lock was taken), the editor shows **View their version / Keep mine**;
  *Keep mine* re-saves against the new hash. The user's version stands.
- Answers and Agree carry the question's hash too, so the user never agrees to a recommendation
  the agent changed after the card was drawn (08, 11).

## Validity, completeness and progress

- Every write is validated at the **valid** level (04), for the sections it writes. Invalid
  writes are refused, whoever makes them; for users the editors make invalid input impossible in
  the first place (Q8). References elsewhere in the document that a write leaves dangling (the
  user deletes AC-2 that *Scenarios checked* cites) don't block it: they become complete-level
  `ref_stale` issues (04).
- Completeness is computed after every write, per section, document and stage:
  - section: `missing` (required, empty) · `empty` (optional, empty) · `open` (filled, but linked to
    an open or not-yet-incorporated question, or holding a `ref_stale` reference) · `done` (filled,
    none of these).
  - document: done when every required section is done and its coverage rules hold.
  - stage: done when every document of the stage is done; every live requirement has a delta spec
    (spec stage, `has_doc`, 04); every interview question of the stage is settled or out of scope
    (Q32); every feedback point against the stage is addressed (03 § 7); and the **play-back**
    is agreed.
- **Progress** (Q26, Q31): a bar per document (done required sections ÷ required sections,
  coverage counted as one item per rule) and an overall bar per stage. When the overall bar drops
  — e.g. the agent adds a requirement block — the UI says why ("Added REQ-7: 3 parts to fill").
  The open-question count is shown separately.

## Schema versions (M14)

Each draft records the `schema_sha` of the rule file it was created under. Writes are validated
against that pinned version, so a schema change in `assets/schemas` never invalidates a draft
mid-session.

Drafts are **migrated** to the current schema when their stage opens or reopens, and at Finalise
if the store's schema has changed since (publishing would fail otherwise):
- new sections appear empty; new required ones show as missing;
- content of a section the new schema dropped moves to `notes` under "Moved when the schema
  changed", with an activity line;
- content that is invalid under the new schema stays, marked with a complete-level
  `schema_changed` issue naming the rule; the agent is woken to fix it.

A Finalise that needed a migration returns the stage to `drafting` with the issues listed.

## Publishing (Q44, Q58, Q61)

**Finalise** is available when the stage is complete (above), including the **play-back
question**: a `confirm` question summarising the stage, which the user must answer *yes*, like
any other question (08; grilling's "don't act until the user confirms a shared understanding").
Finalise:

1. Freezes the stage (state `publishing`; further writes are refused with `stage_publishing`) and
   releases the drafting hold (03 § 2).
2. Legion starts the publish run. The agent calls `publish_render(stage)`, which records the
   sha256 of each file (`DraftStage.render`). It writes each file with Legion's `docs_write`,
   checks `report(dry_run=true)` and reports `DONE`, attesting the versions.
3. Legion's guards (including the publish-render guard, 03 § 5) and the store's valid+complete
   checks run. The outcomes are in § Stage states.

Published files for a stage, under `changes/<id>/tickets/<ticket>/`:

| File | From |
|------|------|
| `intent.md`, `requirements.md`, `risk.json`, `spec.md`, `specs/REQ-n.md`, `oracle.json`, `environment.json`, `tickets.json` | the stage's draft documents, rendered canonically |
| `questions.md` | generated from the interview: every question of the stage as `- [x] Q-n: … — <answer>`, so Legion's G-I3 holds |
| `supporting/interview.json` | the stage's questions, plus earlier-stage questions they depend on as `referenced` (05) |
| `supporting/decisions.md` | settled questions in plain words, newest last |
| `supporting/comments.md` | every comment thread on the stage's documents, resolved ones included |
| `supporting/notes.md` | the agent's scratch notes |
| `supporting/activity.md` | plain-language activity since the previous publish: who changed which section when, undos (10) |

Raw agent transcripts and run logs are not published here; Legion already keeps them under
`control/runs/` (Q30).

## Persistence

Tables in `state.db`, prefixed `draft_`: `draft_workspaces`, `draft_stages`, `draft_docs`,
`draft_sections`, `draft_changes` (the append-only change log, 10), `draft_comments`,
`draft_feedback` (index of feedback documents and which points are addressed),
`draft_bookmarks`. Locks and focus are in memory. The drafting component writes in one
transaction per tool call (all-or-nothing), serialised per change.
