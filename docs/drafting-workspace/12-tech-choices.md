# 12 — Tech choices

The drafting component is part of Legion (Q43, Q47, Q50), so it uses **Legion's stack**.
Check versions and API names against each project's docs before building.

## Controller (Python)

| Area | Choice | Why |
|------|--------|-----|
| Web, REST, SSE | Starlette (already Legion's) | One app, one listener; same auth and CSP |
| Agent tools | The `mcp` Python SDK (already used for `/mcp`), mounted at `/drafting/mcp` on the agent listener | Same gateway token pattern and OpenShell `protocol: mcp` inspection (Q48) |
| Models | pydantic | Request and response models; Legion's `scripts/gen_types.py` generates the frontend's TypeScript types from them |
| JSON documents | `jsonschema` (Draft 2020-12, already used) | `interview.json`, `risk.json`, `oracle.json`, … |
| Markdown parsing | `markdown-it-py` with the GFM table plugin (`mdit-py-plugins`) | Parse into a token tree and validate the tree (04), never regexes. The one parser for drafts and published documents |
| Persistence | SQLite `state.db` (Legion's), new `draft_*` tables | Same backups and restart story; drafts survive controller restarts |
| Ids | ULIDs for change records, comments and turns; schema ids (`O-3`, `REQ-4`, `Q-12`) for content | Sortable in logs; schema ids are readable |
| Hashing | SHA-256 over normalised content, first 8 hex | Section guards (06) |
| Diff | `difflib` for change summaries and the published activity history | Standard library |

## Frontend (React, in Legion's `frontend/`)

Legion's frontend is React 19, Vite, Tailwind 4, shadcn (on `@base-ui/react`), sonner and bun
(`frontend/package.json`). It has no router library, no state library and no markdown renderer.

| Area | Choice | Why |
|------|--------|-----|
| Components | shadcn and Tailwind, as now | One look across Legion (Q50) |
| Rich editing | **TipTap (ProseMirror)** with a **restricted schema per section format**, built from the section's rule (04) | ProseMirror enforces a document schema, so content the section can't hold can't be typed or pasted (Q8). `prose`: paragraphs plus bold, italic, inline code and links. `list`: a bullet list of single paragraphs, with ids shown as read-only atoms. `table`: fixed columns from `columns`, with rows added and removed only. `choice`: a select, not an editor. `item_ref`: a picker, not an editor |
| Markdown in and out of the editor | **Server-side canonical serialisation**: the browser sends the editor's JSON, the controller converts it to canonical markdown and validates it. Loading works the other way | The server is the only validator (Q62), so it should also be the only serialiser. Avoids subtle differences between a JS and a Python markdown round trip. Fallback: a matched JS serialiser (`prosemirror-markdown`) with round-trip tests against the Python parser |
| Rendering | `react-markdown` + `remark-gfm` + a small plugin for `[[wiki links]]`, id chips and `item_ref` chips | Read-only rendering of drafts and published documents. Raw HTML stays disabled |
| Word diffs | `diff` (jsdiff, `diffWords`) | Change highlights (10) |
| Live updates | `EventSource` on the existing change stream (11) | Matches `lib/streams.ts` |
| State | React context and reducers, as in Legion's UI | No new state library |
| Tests | `bun test` + happy-dom + Testing Library (Legion's setup) | Same CI |

**Round-trip risk.** Whenever markdown passes through an editor, formatting can drift: list
markers, escaping, emphasis style. Mitigations:
- one canonical serialiser on the server
- editor schemas restricted so they can't express anything the formats don't allow
- a property test (Hypothesis, already in Legion's test deps): for random valid sections, parse →
  editor JSON → serialise is identity
- saves compare hashes, so a no-op save writes nothing.

## Not used, and why

| Dropped | Why |
|---------|-----|
| Separate Node/TypeScript drafting service | Q47: stick to Legion's stack; Q43: inside the controller |
| WebSocket | Legion already follows changes over SSE; actions are ordinary POSTs |
| assistant-ui | Q7, Q17: documents are the main surface, not a chat thread |
| Zustand | Legion's UI doesn't use a state library; context and reducers are enough |
| Yjs / CRDT co-editing | One user plus the agent (Q6); section locks and guards cover it (QL1) |
| Vercel AI SDK / any new agent loop | Claude Code in the sandbox is the loop; Legion owns turns (Q5, Q49) |
| Raw markdown editing (CodeMirror) | Q8: the user mustn't be able to enter anything the schema rejects |
| A separate drafting CLI or stdio MCP | Not in v1; added only if scripted sessions show it's needed (Q63) |
