# 06 — Draft model

Drafts live in the **drafting component** inside the Legion controller (Q43), in its own tables in
Legion's `state.db`. Legion's document store is the **published record** and is never edited
directly; every acceptance publishes a new version into it (Q35, Q45, Q58).

## Stages and documents

Every change goes **goal → intent → requirements → spec** (Q46, QR2a). One drafting workspace
holds all stages of a change (Q56).

| Stage | Legion ticket | Draft documents | Who edits | Sign-off |
|-------|---------------|-----------------|-----------|----------|
| `intent` | `intent` (new) | `intent` | user + agent | **H-0**, the user |
| `requirements` | `intake` | `requirements`; `risk` (read-only to the user) | user + agent | H-1, decision owner |
| `spec` | `design` | `spec`, `specs/REQ-n` (one per requirement); `oracle`, `environment`, `tickets` (read-only to the user) | user + agent | critique, then H-E1, decision owner |
| all | — | `interview`, `notes` | `interview`: agent asks, user answers; `notes`: agent | published as supporting documents |

Read-only documents (`risk`, `oracle`, `environment`, `tickets`) can be commented on; the agent
changes them (Q59, Q40). The user never hand-edits JSON.

Each stage has a **mode**, `explore` or `draft_first`, chosen when the stage opens and switchable at
any time (Q55). The mode only changes how the agent behaves (08); the model is the same.

Stage state: `not_started → drafting → published (awaiting sign-off) → accepted`. A rejection, or
the user pressing **Reopen**, goes back to `drafting` (Q56). Reopen is available **only until delivery starts** (the change's `delivery` stage has a ticket under way). After that, changing the intent means starting a new change (D1). Reopening an accepted stage marks
later stages **needs review**, following Legion's `stale` rules.

## Entities

```python
class DraftWorkspace:        # one per change
    change_id: str
    rev: int                 # monotonic; +1 per applied change record (10)

class DraftDoc:
    change_id: str
    doc: str                 # "intent", "requirements", "specs/REQ-4", "interview", …
    stage: str
    schema: str              # bound schema name (04)
    title: str
    retired_ids: list[str]   # item and block ids never to be reused
    created_rev: int; updated_rev: int
    deleted_rev: int | None  # tombstone (e.g. a delta spec whose requirement was removed)

class Section:               # the unit of editing, locking, comments and history
    doc: str
    key: str                 # "outcomes", "REQ-4.statement", or "Q-12" in the interview
    content: str             # canonical markdown (or JSON for interview questions)
    hash: str                # first 8 hex of sha256(normalised content)
    rev: int                 # workspace rev of its last change
    last_actor: Actor

class Lock:                  # soft lock, held by a person's open editor (QL1)
    doc: str; section: str
    holder: Actor            # always a user in v1
    acquired_at: datetime; expires_at: datetime

class AgentFocus:            # advisory: "agent is writing here"
    doc: str; section: str; turn_id: str; until: datetime

Actor = {"kind": "agent" | "user", "id": str, "turn_id"?: str}
```

Sections come from the schema: fixed `sections`, plus each field of each `repeat` block. For the
interview, each question is a section (08).

## Locks (QL1)

Modelled on Claude's artifact editing: whoever is working in a section is visible, and the agent
never starts work that is bound to fail.

- Opening the editor on a section **acquires a soft lock** for that user. The browser renews it
  every 30 s while the editor is open; it expires **2 minutes** after the last renewal, or at once
  when the editor closes (save or cancel).
- While a section is locked by a user, every agent write to it is refused with `section_locked`
  (holder, `expires_at`). The agent works elsewhere or asks.
- The agent marks the section it is about to write with **focus** (advisory, 60 s). The UI shows
  "Agent is writing here…". A user may still open the editor; that takes the lock and the agent's
  next write fails with `section_locked`. The user always wins.
- Locks are not durable: a controller restart drops them, and the browser re-acquires on reconnect.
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

## Validity, completeness and progress

- Every write is validated at the **valid** level (04). Invalid writes are refused, whoever makes
  them; for users the editors make invalid input impossible in the first place (Q8).
- Completeness is computed after every write, per section, document and stage:
  - section: `missing` (required, empty) · `empty` (optional, empty) · `open` (filled, but linked to
    an open or not-yet-incorporated question) · `done` (filled, no such links).
  - document: done when every required section is done and its coverage rules hold.
  - stage: done when every document of the stage is done and every interview question of the
    stage is settled or out of scope (Q32).
- **Progress** (Q26, Q31): a bar per document (done required sections ÷ required sections,
  coverage counted as one item per rule) and an overall bar per stage. When the overall bar drops
  — e.g. the agent adds a requirement block — the UI says why ("Added REQ-7: 3 parts to fill").
  The open-question count is shown separately.

## Publishing (Q44, Q58, Q61)

**Finalise** is available when the stage is complete. That includes the agent's **play-back
question**: a `confirm` question summarising the stage, which the user must agree to, like any
other question (08; grilling's "don't act until the user confirms a shared understanding").
Finalise:

1. Freezes the stage (state `publishing`; further writes are refused with `stage_publishing`).
2. Wakes the stage's agent with a *publish* turn (03). The agent calls `publish_render(stage)`,
   writes each returned file with Legion's `docs_write`, checks `report(dry_run=true)` and reports
   `DONE`, attesting the versions.
3. Legion's guards and the store's valid+complete checks run as normal. On success the stage
   becomes `published` and waits for its sign-off; on failure the stage returns to `drafting` and
   the problem appears as a plain-language note or a new Interview question, never a raw error.

Published files for a stage, under `changes/<id>/tickets/<ticket>/`:

| File | From |
|------|------|
| `intent.md`, `requirements.md`, `risk.json`, `spec.md`, `specs/REQ-n.md`, `oracle.json`, `environment.json`, `tickets.json` | the stage's draft documents, rendered canonically |
| `questions.md` | generated from the interview: every question of the stage as `- [x] Q-n: … — <answer>`, so Legion's G-I3 holds |
| `supporting/interview.json` | the interview questions of the stage |
| `supporting/decisions.md` | settled questions in plain words, newest last |
| `supporting/comments.md` | every comment thread on the stage's documents, resolved ones included |
| `supporting/notes.md` | the agent's scratch notes |
| `supporting/activity.md` | plain-language activity since the previous publish: who changed which section when, undos (10) |

Raw agent transcripts and run logs are not published here; Legion already keeps them under
`control/runs/` (Q30).

## Persistence

Tables in `state.db`, prefixed `draft_`: `draft_workspaces`, `draft_docs`, `draft_sections`,
`draft_changes` (the append-only change log, 10), `draft_comments`, `draft_bookmarks`.
Locks and focus are in memory. The drafting component writes in one transaction per tool call
(all-or-nothing), serialised per change.
