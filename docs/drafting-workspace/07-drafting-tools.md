# 07 — Drafting tools (`/drafting/mcp`)

The agent edits drafts **only** through these tools (Q42). They are served by the drafting
component at `/drafting/mcp` on Legion's agent listener (Q48), offered only to drafting roles
(`explorer`, `intake`, `planner` while drafting), and authorised with the same gateway-injected,
ticket-scoped token as `/mcp`. Legion's own tools (`docs_*`, `report`, `progress`, `inbox`…) stay on
`/mcp` and are used for publishing (06).

The browser uses the **same operations** over REST (11), with `actor.kind = "user"`. One write
path for both actors.

v1 is MCP only. A thin CLI over the same API, taking long content from files, is added only if
scripted test sessions show the agent struggling with long content or escaping (Q63).

## Conventions

- `doc` is a draft document key (`intent`, `requirements`, `specs/REQ-4`, `notes`, …).
- `section` is a section key (`outcomes`, `REQ-4.statement`, `Q-12` in the interview).
- Every write returns `rev`, the new `hash` of each changed section, `issues` (complete-level, for
  information) and the document's `progress`.
- Writes are all-or-nothing per call.
- There is **no force option**. On `conflict` or `section_locked` the user's work stands; the agent
  re-reads and rebuilds, or works elsewhere.
- Every applied write appends change records (10) with `actor: {kind: "agent", turn_id, call_id}`.
- Everything the user sees from the agent is posted through these tools: section content,
  questions, comment replies, activity lines (Q60). The agent's raw text output is never shown.

## Read

| Tool | Input | Output |
|------|-------|--------|
| `draft_overview` | — | stages (state, mode, progress), documents (title, status, progress), open question count, open comment threads, `rev`, and `since_last_turn`: what the user changed, answered or commented since the agent's previous turn |
| `draft_read` | `doc`, `sections?`, `since_rev?` | `rev`, title, sections `[{key, heading, content, hash, rev, last_actor, status, linked_questions, locked_by?}]`; with `since_rev`, only sections changed since then plus `removed_sections` |
| `draft_schema` | `doc` | the rule file bound to the document (04) and its plain-language guidance |
| `interview_read` | `stage?`, `status?` | questions with their status, recommendation, answer, dependencies and linked sections (08) |
| `comments_list` | `status?` (`open` by default), `doc?` | threads: anchor (doc, section, quoted text), messages |

## Write: documents and sections

| Tool | Input | Notes |
|------|-------|-------|
| `section_set` | `doc`, `section`, `content`, `if_hash` | Replace a whole section. `if_hash: null` = "I expect it empty". List items without ids get fresh ids; existing ids must be kept. |
| `section_edit` | `doc`, `section`, `edits: [{find, replace, nth?}]` | Exact find-and-replace. Each `find` must match exactly once unless `nth` is given. Edits apply in order; if any fails, none apply. Preferred for changes to existing text. |
| `section_clear` | `doc`, `section`, `if_hash` | |
| `block_add` | `doc`, `title`, `fields: {key: content}` | Adds a repeat block (`REQ-n`); returns its id. In the spec stage also creates the empty `specs/REQ-n` draft. |
| `block_retire` | `doc`, `block_id`, `reason` | Removes a block; its id is retired. A block last written by the user needs an Interview question settled first (`needs_user_confirmation`). |
| `block_retitle` | `doc`, `block_id`, `title` | |
| `focus` | `doc`, `section` | Advisory "agent is writing here" for 60 s (06). Optional but expected before long writes. |
| `notes_append` | `text` | Appends to the agent's scratch notes (`notes`). Notes are free markdown under the `markdown` schema. |

## Write: interview (08)

| Tool | Input | Notes |
|------|-------|-------|
| `questions_ask` | `questions: [Question]` | Adds a batch: the current frontier. Each question has a title, body, kind and options, a **recommendation** with a short why when there are grounds for one (T2), `depends_on`, `sections` it informs, and `stage`. Ids `Q-n` are assigned. |
| `question_revise` | `id`, changes | Only while the question is unanswered. |
| `question_withdraw` | `id`, `reason` | When a question no longer matters. |
| `question_incorporated` | `id`, `sections` | Marks that the answer has been worked into those sections; their links to the question are removed (Q29). |
| `question_link` | `id`, `sections`, `unlink?` | Adjust which sections show the question. |

The user answers questions; the agent cannot (08).

## Write: comments and activity

| Tool | Input | Notes |
|------|-------|-------|
| `comment_reply` | `thread`, `text`, `resolve?` | Answer a question, explain a fix, or point to a new Interview question. |
| `activity_post` | `text`, `doc?`, `section?` | One plain-language line in the activity feed ("Drafted Scenarios from your answers"). Most activity lines are generated from change records (10); use this for things they can't express. |

## Publish

| Tool | Input | Output |
|------|-------|--------|
| `stage_check` | `stage` | `{valid, complete, issues}`: what still blocks Finalise, in plain words |
| `publish_render` | `stage` | Only during a publish turn. `files: [{path, content, schema}]`: every file to write with Legion's `docs_write` (06 § Publishing) |

## Registered descriptions (agent-facing)

These strings are the `description` each tool is registered with on `/drafting/mcp`. With
`skills/drafting-protocol.md`, they are everything the agent knows about drafting. They are held to
the standard of `reference/claude-docs-editing-guide.md` (Q66): say when to call the tool, what it
returns, the guard, and the fix for each refusal, with one concrete example. The skill gives the
reasoning; a description must work on its own when the agent re-reads it mid-turn.

| Tool | Description |
|------|-------------|
| `draft_overview` | "Call first in every turn. Stages (state, mode, progress), documents (status, progress), open questions, open comment threads, the workspace `rev`, and `since_last_turn`: every edit, answer, Not sure, comment, undo and stage event by the person since your last turn. Read the documents it names with `draft_read(doc, since_rev=<your last rev>)` before editing them." |
| `draft_read` | "Sections of a draft document with their `hash` (the guard for `section_set`), `rev`, last author, status (missing / empty / open / done), linked questions, and `locked_by` if the person is editing. `since_rev` → only sections changed since then, plus `removed_sections`. No read needed between your own writes: each write returns the new hashes. Example: `draft_read(doc=\"intent\", sections=[\"outcomes\"])`." |
| `draft_schema` | "The rules for a document: sections in order, required or not, format (prose: paragraphs only; list: one flat list; table: these exact columns; choice: one of these values), ids, reference lists and their allowed targets, coverage rules, and guidance on what good content looks like. Read it before the first write to a document type." |
| `interview_read` | "The Interview: questions with status (open, settled, out of scope, withdrawn; an open question whose dependencies are unsettled is shown as waiting), recommendation, answer, whether they agreed with your recommendation, dependencies, linked sections and whether each answer is incorporated. Filter with `stage` and `status`." |
| `comments_list` | "Comment threads (open by default): the document, section and quoted words they're anchored to, and their messages. Answer each thread that woke you with `comment_reply`." |
| `section_set` | "Write a whole section. `if_hash` = the hash from your latest read or write of it, or null if you expect it empty. List items without an id get the next one; keep existing ids exactly. Refusals: `conflict` (it changed: rebuild on `data.current_content`, keep their words), `section_locked` (they're editing: work elsewhere), `invalid` (`data.issues` names the rule). Prefer `section_edit` for changes to existing text. Example: `section_set(doc=\"intent\", section=\"who\", content=\"- Finance ops lead: runs month-end\", if_hash=null)`." |
| `section_edit` | "Exact find-and-replace inside a section: the person sees their words stay and yours appear. Each `find` must match exactly once (whitespace included) unless `nth` is given; edits apply in order, all or none. `find_none`/`find_ambiguous` return the current content: quote what stands. Example: `section_edit(doc=\"intent\", section=\"why\", edits=[{\"find\": \"by hand\", \"replace\": \"by hand and re-keying PDFs\"}])`." |
| `section_clear` | "Empty a section. Guarded by `if_hash`. Content the person wrote → `needs_user_confirmation`: ask first." |
| `block_add` | "Add a repeating block (a requirement) with its title and fields; returns its id (`REQ-n`, assigned, never reused). In the spec stage also creates its empty delta spec. Example: `block_add(doc=\"requirements\", title=\"Flag invoices with no purchase order\", fields={\"statement\": \"…\", \"from\": \"- S-2\", \"priority\": \"Must\"})`." |
| `block_retire` | "Remove a block; its id is retired. A block the person wrote → `needs_user_confirmation`: ask a question first and retire only on their answer." |
| `block_retitle` | "Change a block's title; its id stays." |
| `focus` | "Show \"Agent is writing here…\" on a section for 60 s before a long write. Advisory: if the person opens the editor there, your write gets `section_locked`." |
| `notes_append` | "Append to your scratch notes: facts you found (with where from), reasoning the person may want later. Published as supporting material; never a place for decisions the person hasn't made." |
| `questions_ask` | "Ask the current frontier: every question whose prerequisites are settled, at most about 5, in one call. Each needs a plain `title`, `body`, `kind` and `options`, the `sections` it informs, and `stage`; add a `recommendation` {answer, why} only when something the person said supports it (then word the title so Agree accepts it), otherwise omit it so nothing is pre-selected. Never introduce a new idea through an option label: ask about it on its own first; `depends_on` for questions that must wait. Returns ids `Q-n`. Then end your turn: answers wake you." |
| `question_revise` | "Change an unanswered question (wording, options, recommendation), e.g. after Not sure. Answered questions can't be revised." |
| `question_withdraw` | "Withdraw a question that no longer matters, with a one-line reason the person sees." |
| `question_incorporated` | "After you have written a settled answer into its sections, mark them incorporated: the links go and the sections can count as done. Do this in the same turn as the write." |
| `question_link` | "Add or remove the sections a question is shown under." |
| `comment_reply` | "Reply in a comment thread: the answer, the change you made, or the Interview question you asked instead (\"Asked in the Interview: Q-7\"). Short: about 20 words. `resolve=true` only when the person's point is fully dealt with." |
| `activity_post` | "One plain-language line in the activity feed for something change records can't express (\"Wrote Scenarios from your answers; two questions left\"). Not for every edit." |
| `stage_check` | "What still blocks Finalise for a stage, in plain words: empty required sections, uncovered intent items, open questions, unincorporated answers, a missing play-back." |
| `publish_render` | "Publish turns only. The stage's files rendered for the document store, with their paths and schemas. Write each with `docs_write` on the legion server, `report(dry_run=true)`, then `report(DONE)` attesting them. Don't edit the rendered content." |

## User-only operations (REST, 11)

Only the user can do these. There are deliberately no agent tools for them:

- answer a question, **Agree** with its recommendation, **Agree with all remaining**, mark it **Not
  sure**, or put it **out of scope** (08)
- "That's all for now" (wakes the agent)
- start a comment thread (the agent can only reply and resolve)
- undo a change, undo a turn, restore a section version (10)
- choose or switch the stage mode; **Finalise**; **Reopen**
- acquire, renew and release section locks

## Errors

```json
{"ok": false, "error": {"code": "conflict", "message": "Someone changed this section since you read it.",
  "data": {"doc": "intent", "section": "outcomes", "current_hash": "9b1f20ac",
           "current_content": "…", "rev": 52, "last_actor": {"kind": "user"}}}}
```

`conflict`, `find_none` and `find_ambiguous` always carry the section's current content, hash, rev
and last actor, so the agent can rebuild its edit without another read.

| Code | When | Agent should |
|------|------|--------------|
| `invalid` | valid-level schema rule broken; `data.issues[]` (04) | fix and resend |
| `conflict` | `if_hash` mismatch | rebuild from the current content; keep the user's text |
| `find_none` / `find_ambiguous` | `section_edit` target missing or not unique | quote exactly, or add `nth` |
| `section_locked` | the user is editing that section; `data.holder`, `data.expires_at` | work elsewhere; come back after expiry or when told it's free |
| `id_changed` / `id_retired` | an item or block id was altered or reused | keep ids as read; never invent them |
| `ref_unresolved` | an `item_ref` item doesn't exist in the referenced document | use `draft_read` on that document and pick a real id |
| `needs_user_confirmation` | removing user-written content | ask an Interview question first |
| `stage_readonly` / `stage_publishing` | the stage is published, accepted or being published | ask the user to Reopen, via an Interview question |
| `unknown_doc` / `unknown_section` | bad reference | `draft_overview` |
| `too_large` | over the size cap | split or shorten |
