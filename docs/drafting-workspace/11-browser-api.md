# 11 — Browser API (REST + SSE)

The drafting UI is part of Legion's frontend (Q50, Q64) and talks to the controller the way the
rest of that UI does: **JSON POSTs for actions, server-sent events (SSE) to follow state**, served by
Legion's Starlette app on the operator listener (`server.host:port`). No WebSocket.

User actions call the **same operations** as the agent's drafting tools (07), with
`actor = {kind: "user", id: <operator id>}`. The validator, guards, locks and change log are
shared; there is one write path.

The endpoints below also cover every **user-only operation** in 07, which deliberately have no
agent tool:
- answer, agree, agree-all-remaining, not sure, out of scope
- that's all for now, leaving the Interview
- starting a comment thread
- undo a change or a turn, restore a section version
- stage mode, Finalise, Reopen
- lock acquire, renew and release.

## Auth and identity (R2)

v1 keeps Legion's existing trust model (03 § 8): one trusted person per deployment (Q6), the
optional shared operator token on `/api/*`, and no user login. The user id on change records and
answers is the name the UI already sends as `approver` (from `localStorage('approver')`), recorded
as `{kind: "user", id: <name>}` or `user:<name>`. It records who acted; it doesn't control access.
The UI's existing Content Security Policy also covers drafts, which display agent-authored text.

## Conventions

- Base path: `/api/changes/{cid}/drafts`.
- Requests and responses are JSON. Request and response types are pydantic models in the
  controller; Legion's `scripts/gen_types.py` generates the TypeScript types for the frontend.
- Every write returns the same shape as the matching tool: `{ok: true, rev, hashes, issues,
  progress}` (`hashes`: section key → new hash) or `{ok: false, error: {code, message, data}}`
  (07 § Errors). `message` is plain
  language and safe to show; the UI never shows `code`.
- `client_id` (a UUID from the browser) is echoed on the resulting events, so the tab that made a
  change can tell its own edits from others'.

## Endpoints

### Read

| Method | Path | Returns |
|--------|------|---------|
| GET | `/` | Overview: stages (state, mode, progress), documents, open question and comment counts, `rev`, the viewer's bookmarks. Same data as `draft_overview` minus `since_last_turn` |
| GET | `/docs/{doc}` | `draft_read` output. `?since_rev=` returns only changed sections |
| GET | `/docs/{doc}/schema` | The rule file (04), for the editors to restrict input |
| GET | `/docs/{doc}/refs/{section}` | The picker options for an `item_ref` section or field: `[{id, text, doc, section}]` |
| GET | `/interview` | `interview_read`. `?stage=&status=` |
| GET | `/comments` | `comments_list`. `?status=&doc=` |
| GET | `/feedback` | `feedback_list` for every stage, with what the agent did per point. `?stage=&status=` |
| GET | `/history` | Change records, newest first (10). `?doc=&section=&turn=&before_rev=` |
| GET | `/published/{stage}` | Published versions of the stage's documents in Legion's store, with the sign-off state |

### Edit

| Method | Path | Body | Notes |
|--------|------|------|-------|
| POST | `/docs/{doc}/sections/{section}/lock` | `{client_id}` | Acquire or renew the soft lock (06). Returns `expires_at`. Renew every 30 s while the editor is open. Held by another tab → `section_locked` with `data.same_user: true` |
| DELETE | `/docs/{doc}/sections/{section}/lock` | `{client_id}` | Release it (editor closed). Only the holding tab can release |
| PUT | `/docs/{doc}/sections/{section}` | `{content, if_hash, client_id}` | Save. Same rules as `section_set`. `conflict` returns the current content for **View theirs / Keep mine** |
| POST | `/docs/{doc}/blocks` | `{title, fields}` | `block_add` |
| DELETE | `/docs/{doc}/blocks/{block_id}` | `{reason}` | `block_retire`. The UI confirms first and lists what references the block |
| PATCH | `/docs/{doc}/blocks/{block_id}` | `{title}` | `block_retitle` |

### Interview (08)

| Method | Path | Body | Notes |
|--------|------|------|-------|
| POST | `/interview/{qid}/answer` | `{answer: {value \| values \| text \| fields, other_text?, note?}, if_hash}` | An answer of the user's own, or a changed one (Q20). Also **Change answer** on a settled question |
| POST | `/interview/{qid}/agree` | `{if_hash, note?}` | Accept the recommendation as the answer. Recorded as `agreed_with_recommendation: true` |
| POST | `/interview/agree-all` | `{questions: {qid: hash}}` | Agree with the listed open questions' recommendations, exactly the ones the confirmation showed. The play-back and questions without a recommendation are refused |
| POST | `/interview/{qid}/not-sure` | `{if_hash, note?}` | Leaves the question open and flags it |
| POST | `/interview/{qid}/out-of-scope` | `{if_hash, note?}` | Only for questions no section links to (Q32) |
| POST | `/interview/done-for-now` | — | "That's all for now": wakes the agent at once (Q21) |
| POST | `/interview/leave` | `{client_id}` | The Interview panel closed, or the page is unloading (`navigator.sendBeacon`). Wakes the agent at once if answers are waiting |

`if_hash` is the question's hash when the card was drawn. If the agent revised it since, the
request is refused with `conflict` and the current question, and the card redraws (08).
Answering a question never wakes the agent by itself; the rules are in 08 § When answers reach
the agent.

### Comments (Q16, Q25)

| Method | Path | Body |
|--------|------|------|
| POST | `/comments` | `{doc, section, quote?, prefix?, suffix?, text}`: a new thread anchored to selected text (or the whole section) |
| POST | `/comments/{thread}/reply` | `{text}` |
| POST | `/comments/{thread}/resolve` | — |

A new thread or a reply wakes the agent (Q9, Q36).

### History and undo (10)

| Method | Path | Body |
|--------|------|------|
| POST | `/undo/change/{change_id}` | — |
| POST | `/undo/turn/{turn_id}` | — |
| POST | `/docs/{doc}/sections/{section}/restore` | `{rev}`: restore an older version (a new change by the user) |
| POST | `/seen` | `{doc, rev}`: move the viewer's bookmark |

### Stages

| Method | Path | Body | Notes |
|--------|------|------|-------|
| POST | `/stages/{stage}/start` | `{mode: "explore" \| "draft_first"}` | Opens the stage and wakes its agent |
| POST | `/stages/{stage}/mode` | `{mode}` | Switch at any time (Q55) |
| POST | `/stages/{stage}/finalise` | — | Only when `stage_check` says complete. That includes the stage's play-back `confirm` question being settled, answered yes (06 § Publishing). Freezes the stage and releases the drafting hold, which starts the publish run (03 § 2). Refused with `stage_incomplete` otherwise |
| POST | `/stages/{stage}/reopen` | `{reason?}` | An accepted stage back to drafting, as a replan on a new ticket instance (03 § 6); started later stages are frozen and marked needs review (Q56). Refused with `delivery_started` once delivery is under way (D1) |

H-0, H-1 and H-E1 sign-offs use Legion's existing ticket actions
(`POST /api/changes/{cid}/tickets/{ticket_id}/action`). The drafting UI shows them; it doesn't
duplicate them. A rejection's reason becomes feedback (03 § 7).

## Event stream

Drafting events go on the **existing change stream** `/api/changes/{cid}/events`, not a second
SSE connection. The UI already holds that stream open for the change view; Legion's tickets,
sign-offs and run states arrive there too, and the drafts view needs them. Browsers also limit
concurrent SSE connections per host.

**This is new infrastructure, not an addition.** Today the stream sends whole-state snapshots
(`changes`, `attention`, `state`) keyed on `ctl.version`, with no event ids, no `Last-Event-ID`
handling and no replay. The drafting events need all three. The existing snapshot events keep
working unchanged alongside them.

- Each drafting event carries an SSE `id` of `<epoch>:<seq>`. `epoch` identifies the controller
  process (set at start-up); `seq` is a per-change monotonic sequence, separate from `rev`.
- On connect, or after `Last-Event-ID` is too old, the server sends `drafts_snapshot`. This is the
  overview plus the open document (if the client passed `?doc=`), pending locks and focus, the open
  question list and open comment threads.
- On reconnect with `Last-Event-ID`, the server replays missed events from a bounded in-memory ring
  (for example the last 1 000). If the id is from another epoch (the controller restarted) or
  older than the ring, it sends a fresh `drafts_snapshot` instead.
- `doc_changed` carries the changed sections' content, so the client patches its cache without
  another GET.

| Event | Payload | Drives |
|-------|---------|--------|
| `drafts_snapshot` | see above | full reset of the client's drafts state |
| `doc_changed` | `doc, rev, changes` (change records, 10), `sections: [{key, content, hash, status}]`, `progress`, `client_id?` | rendering, highlights, unread dots, progress bars |
| `doc_index` | the document list (after a block is added or retired, a delta spec is created, a stage changes) | sidebar and Drafts list |
| `lock_changed` | `doc, section, holder?, expires_at?` | "You're editing" / "Locked by …" |
| `focus_changed` | `doc, section, turn_id?, until?` | "Agent is writing here…", follow-agent |
| `question_added` / `question_changed` | the question(s) (08) | Interview document, section links, open count |
| `comment_added` / `comment_changed` | the thread | comment rail, open count |
| `activity` | `{text, doc?, section?, actor, at, turn_id?}` | activity feed |
| `turn_state` | `{ticket, turn_id, state: "waking" \| "started" \| "progress" \| "finished" \| "failed", message?}` (from Legion, Q49) | "Agent is waking up / working / done" |
| `stage_state` | `{stage, state, mode, ticket_id, needs_review, signoff?, note?}` (06 § Stage states) | stage header, Finalise and Reopen buttons |
| `feedback_changed` | the feedback item and its points | Interview feedback card, Finalise blockers |

## Client state

The drafts view keeps a small store of its own: document cache by key, overview, interview, comments,
locks, focus, bookmarks, navigation history and the last event id. It's built with React context and reducers
like the rest of Legion's UI (`lib/streams.ts`, `hooks/use-fetch.ts`). The server is the source of
truth: every mutation waits for the server's reply or event, with no optimistic writes.
