# 10 — Activity, history and undo

Every applied draft write is a small, attributable **change record**. History, highlights, unread
markers, turn summaries, undo, the agent's change notices and the published activity summary are
all queries over these records.

## Change records (`draft_changes`)

Appended by the drafting component for every applied operation, in the same transaction as the
write (06). One record = one workspace `rev`. A tool call may produce several records; they share
`call_id` and `turn_id`.

```python
class DraftChange:
    id: str                    # "dc_…" (ULID)
    change_id: str
    rev: int
    at: datetime
    actor: Actor               # {kind: agent, id: <role>, turn_id, call_id} | {kind: user, id} (06)
    doc: str
    section: str | None
    kind: str                  # see table
    before: str | None         # previous content/value (None when created)
    after: str | None
    edits: list[dict] | None   # section_edited: [{before, after}] from section_edit
    detail: dict | None        # kind-specific (question id, thread id, stage, versions…)
    undo_of: str | None        # set when this record is an undo
```

| Kind | Recorded when |
|------|---------------|
| `section_set`, `section_edited`, `section_cleared` | section content changes |
| `block_added`, `block_retired`, `block_retitled` | repeat blocks change (`REQ-n`) |
| `doc_created`, `doc_deleted`, `doc_restored` | e.g. a delta spec created with its requirement |
| `question_asked`, `question_revised`, `question_withdrawn` | the agent changes the interview |
| `question_answered`, `question_not_sure`, `question_reopened`, `question_out_of_scope` | the user answers |
| `question_incorporated`, `question_linked` | links between sections and questions change |
| `playback_invalidated` | a section changed after the play-back was asked or agreed (08) |
| `feedback_received`, `feedback_addressed` | feedback on the stage arrives (03 § 7); the agent marks points dealt with |
| `schema_migrated` | drafts moved to a new schema version (06) |
| `comment_added`, `comment_replied`, `comment_resolved` | threads change |
| `stage_mode_changed`, `stage_finalised`, `stage_published`, `stage_publish_failed`, `stage_accepted`, `stage_rejected`, `stage_reopened`, `stage_frozen`, `stage_unfrozen` | stage lifecycle (06 § Stage states); `detail` holds published versions, the new ticket id, the failure or the rejection reason |

**Not logged:** locks and agent focus (in memory only, 06), reads, and refused writes (those are
in Legion's run logs).

Everything is kept in v1; the log is never compacted. Indexes: `(change_id, doc, rev)` and
`(change_id, turn_id)`.

## Bookmarks, unread and highlights

`Bookmark = {viewer, change_id, doc, seen_rev}`.

- A document's bookmark moves to the displayed `rev` when the viewer leaves the document, or
  clicks **Done** on the changes bar.
- **Unread** (sidebar dot, Drafts badge): `doc.updated_rev > seen_rev`, and the latest change in
  that range was not made by this viewer.
- For an open document, changes with `rev > seen_rev` by someone else are highlighted:
  - **Section level:** a left margin marker patterned by actor (agent or user), plus "Changed by
    the agent · 2 min ago".
  - **Word level:** inside a changed section, diff the content at `seen_rev` against now (word
    diff on the source text, rendered as insert/delete spans). If more than 60 % changed, mark the
    section "Rewritten" instead.
  - **Removed blocks or documents:** a collapsed "Removed: REQ-5" stub, with **Restore** where undo
    allows it.
  - A **"Changes since you last looked (N)"** bar with ↑/↓ to step through them and **Done**.

## Turn summaries

At the end of each agent turn (reported by Legion, 03), the turn's records are grouped by
document and phrased deterministically from their kinds (no LLM):

```
Agent changed 2 documents · asked 3 questions
  Requirements   REQ-4 added · REQ-2 Statement edited · Priority set on REQ-3
  Intent         Scenarios: S-4 added
  Interview      3 new questions · Q-9 answer worked in
```

Phrases: added / edited / rewritten (a set over existing content) / cleared / removed / retitled /
linked / asked / answer worked in / replied to a comment. Within one turn, several changes to the
same section display as one (first `before` → last `after`). Summaries appear in the Activity tab
and in History.

## History

Per document (header → History): changes newest first, grouped by agent turn or by user editing
session, each with actor, time, plain-language summary and an expandable before/after diff. A
workspace-wide history is the same list, unfiltered. Each entry has **Undo**; a section entry also
has **Restore this version**.

## Undo

`undo_change(change_id)` creates a **new** record that reverses the target, so history stays
linear. Undo is guarded: it only applies if what it reverses is still current.

| Target | Undo | Guard |
|--------|------|-------|
| `section_set` / `section_edited` / `section_cleared` | set the section back to `before` | current content equals the target's `after` |
| `block_added` | retire the block (its id stays retired) | no later change to the block |
| `block_retired` | restore the block **with the same id** (the only way a retired id comes back) | id not otherwise used |
| `block_retitled` | restore the old title | title unchanged since |
| `question_asked` | withdraw the question | still unanswered |
| `question_answered` | reopen the question (answer cleared) | not yet incorporated; otherwise refuse and suggest **Change answer** |
| `comment_resolved` | reopen the thread | — |
| stage records | not undoable; use Reopen | — |

If a guard fails: "This has changed since. Open History to restore an older version."

**Undo turn:** undo every record of one agent turn in reverse order, all-or-nothing; refused if
any record is no longer cleanly reversible.

**Restore this version:** sets the section to that historical content as a new `section_set`
by the user. It is still validated (an old version can fail a newer schema; then the restore is
refused with the reason).

Undo and restore are not possible while a stage is publishing, published or accepted; the user
Reopens first (06). An undo or restore by the user takes and releases the section's lock like a
normal edit.

## Telling the agent what changed

The drafting component keeps the agent's bookmark per stage, `agent_seen_rev`. At each wake:

- the **wake message** (03) lists the records since `agent_seen_rev` whose actor isn't the agent:
  edits (with a short phrase, e.g. "Changed '5 working days' to '3 working days'"), answers, Not
  sure, comments, undos of the agent's edits ("You undid the agent's edit to Outcomes"), and
  stage events (rejection reason, Reopen);
- `draft_overview().since_last_turn` returns the same list on demand.

Each wake records `wake_rev`, the workspace `rev` when the turn starts. `agent_seen_rev`
advances to `wake_rev` only when Legion reports the turn **finished**. If the turn fails, it stays
where it was, so the next wake lists the same records again and nothing the user did is skipped.
Records between `wake_rev` and the end of the turn (the user kept editing) are listed at the next
wake. The agent should `draft_read(doc, since_rev=…)` before editing anything listed.

## Published activity summary (Q61)

At each publish, `publish_render` produces `supporting/activity.md`: a plain-language account of
the stage's records **since the previous publish of that stage**, so reviewers at sign-off can
see who wrote what. Agent turns are summarised as in turn summaries; user edits are listed per
section.

```markdown
# Activity — Requirements, version 2

Since version 1 (published 30 Nov 2026 11:20, sent back: "REQ-2 is too vague").

## 30 Nov 2026

- 13:02 · Miles · REQ-2 Statement rewritten
- 13:05 · Miles · answered Q-14 (agreed with the recommendation)
- 13:06 · Agent · REQ-2 Statement edited to include the 3-day target (from Q-14)
- 13:06 · Agent · REQ-6 added: "Flag invoices with no PO"
- 13:10 · Miles · undid the agent's change to REQ-3 Priority
- 13:12 · Miles · agreed the play-back and finalised

Totals: 9 changes by Miles, 14 by the agent, 2 undos.
```
