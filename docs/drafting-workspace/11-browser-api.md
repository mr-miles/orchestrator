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
- that's all for now
- starting a comment thread
- undo a change or a turn, restore a section version
- stage mode, Finalise, Reopen
- lock acquire, renew and release.

## Auth

v1 uses Legion's existing operator auth for `/api/*` (one human per workspace, Q6). The user id
recorded on change records is the operator identity Legion already uses for sign-offs
(`--approver` / UI login). The UI's existing Content Security Policy also covers drafts, which
display agent-authored text.

## Conventions

- Base path: `/api/changes/{cid}/drafts`.
- Requests and responses are JSON. Request and response types are pydantic models in the
  controller; Legion's `scripts/gen_types.py` generates the TypeScript types for the frontend.
- Every write returns the same shape as the matching tool: `{ok: true, rev, hashes, issues,
  progress}` or `{ok: false, error: {code, message, data}}` (07 § Errors). `message` is plain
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
| GET | `/history` | Change records, newest first (10). `?doc=&section=&turn=&before_rev=` |
| GET | `/published/{stage}` | Published versions of the stage's documents in Legion's store, with the sign-off state |

### Edit

| Method | Path | Body | Notes |
|--------|------|------|-------|
| POST | `/docs/{doc}/sections/{section}/lock` | `{client_id}` | Acquire or renew the soft lock (06). Returns `expires_at`. Renew every 30 s while the editor is open |
| DELETE | `/docs/{doc}/sections/{section}/lock` | — | Release it (editor closed) |
| PUT | `/docs/{doc}/sections/{section}` | `{content, if_hash, client_id}` | Save. Same rules as `section_set`. `conflict` returns the current content for **View theirs / Keep mine** |
| POST | `/docs/{doc}/blocks` | `{title, fields}` | `block_add` |
| DELETE | `/docs/{doc}/blocks/{block_id}` | `{reason}` | `block_retire`. The UI confirms first and lists what references the block |
| PATCH | `/docs/{doc}/blocks/{block_id}` | `{title}` | `block_retitle` |

### Interview (08)

| Method | Path | Body | Notes |
|--------|------|------|-------|
| POST | `/interview/{qid}/answer` | `{value \| values \| text \| fields, other_text?}` | An answer that differs from the recommendation (Q20) |
| POST | `/interview/{qid}/agree` | — | Accept the recommendation as the answer. Recorded as `agreed_with_recommendation: true` |
| POST | `/interview/agree-all` | `{stage?}` | Agree with every remaining **open** question's recommendation. The UI confirms with a count first |
| POST | `/interview/{qid}/not-sure` | `{note?}` | Leaves the question open and flags it (it may be carried forward) |
| POST | `/interview/{qid}/out-of-scope` | `{note?}` | Only for questions no section links to (Q32) |
| POST | `/interview/done-for-now` | — | "That's all for now": wakes the agent at once (Q21) |

Answering a question never wakes the agent by itself. The controller's debounce does (03): about
30 s with no new answer, leaving the Interview, or `done-for-now`.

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
| POST | `/stages/{stage}/finalise` | — | Only when `stage_check` says complete. That includes the stage's play-back `confirm` question being settled, like any other question (06 § Publishing). Starts the publish turn |
| POST | `/stages/{stage}/reopen` | `{reason?}` | Back to drafting; later stages are marked needs-review (Q56). Refused with `delivery_started` once delivery is under way (D1) |

H-0, H-1 and H-E1 sign-offs use Legion's existing sign-off actions (`/api/changes/{cid}/act`). The
drafting UI shows them; it doesn't duplicate them.

## Event stream

**Recommendation:** add the drafting events to the **existing change stream**
`/api/changes/{cid}/events`, not a second SSE connection. The UI already holds that stream open for
the change view. Legion's tickets, sign-offs and run states arrive there too, and the drafts view
needs them (turn state, sign-off waiting). Browsers also limit concurrent SSE connections per host.

- Each drafting event carries `seq`, a per-change monotonic sequence, separate from `rev`.
- On connect, or after `Last-Event-ID` is too old, the server sends `drafts_snapshot`. This is the
  overview plus the open document (if the client passed `?doc=`), pending locks and focus, the open
  question list and open comment threads.
- On reconnect with `Last-Event-ID`, the server replays missed events from a bounded in-memory ring
  (for example the last 1 000). If that isn't possible, it sends a fresh `drafts_snapshot`.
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
| `stage_state` | `{stage, state, mode, needs_review?, signoff?}` | stage header, Finalise and Reopen buttons |

## Client state

The drafts view keeps a small store of its own: document cache by key, overview, interview, comments,
locks, focus, bookmarks, navigation history and `seq`. It's built with React context and reducers
like the rest of Legion's UI (`lib/streams.ts`, `hooks/use-fetch.ts`). The server is the source of
truth: every mutation waits for the server's reply or event, with no optimistic writes.
