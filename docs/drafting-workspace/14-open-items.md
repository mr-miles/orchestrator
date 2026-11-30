# 14 — Open items

## Confirmed against Legion's code (1 Dec 2026)

These were checked against `mr-miles/orchestrator` at `842e559`. The results are written into 03, 04 and
05.

| # | Item | Finding | Where |
|---|------|---------|-------|
| 1 | Provider profile paths | `legion-mcp` can take a second endpoint on the same host:port (OpenShell only forbids sharing with a different protocol). The gateway **allowlists tool names**, so the drafting tools must be listed (`${DRAFTING_TOOLS}`). | 03 § 3 |
| 2 | Attempt accounting | A normal run that ends without a report is prompted again (`ask_again`), then failed, and the failure is an attempt. Consult runs are exempt. | 03 § 4 |
| 3 | Resumed turn with MCP | Legion's **consult** already resumes in place with MCP, never reports and isn't an attempt. Drafting turns are a consult variant: full built-in tools, two MCP servers, and able to start fresh. | 03 § 4 |
| 4 | `signer: requester` | No requester is recorded today. Add `requester` to `POST /api/changes` and to `Change`; an H-0 action is accepted only from that person. | 03 § 1 |
| 5 | `selection.json` shape | JSON with ids at `selected[].id` (`F-n`). `item_ref` and `covers` gain `ids` (a JSONPath subset) for JSON documents. | 04, `examples/schemas/intent.json` |
| 6 | `spec.md` sections | `plan-format` defines `spec.md` only as "the overview tying them together". The proposed sections (05) don't conflict with it. **But** it says delta specs hold "current behaviour, the change, **contracts**, and the acceptance criteria", and our delta-spec schema has no Contracts section. | open: decision D2 |
| 7 | Stale rules | `stale:` works only when a sign-off moves an output's pointer to a **different version**. Then every finished ticket that consumed it, and whose type is `redo`, gets a new instance, and the workflow pauses until nothing else is active. A republished intent signed at H-0 fits this with `agent:intake: redo` and `agent:planner: redo`. | 03 § 1; decision D1 |
| — | Not on the list | Legion already has an A2A `ask_human`: free text, answered by a decision owner, with the agent waiting on an in-memory task. It's kept for other roles; drafting uses the Interview instead. | 03 § 4 |

## Decisions needed

- **D1 — Reopening after delivery has started.** With `redo` on intake and planner, reopening the
  intent after H-E1 redoes the requirements and the design. It re-signs `tickets`, which replans
  builds that may already be committed (Legion never undoes finished work, so this means
  cancelling pending builds and adding new ones). Should Reopen be allowed only **until delivery
  starts**? After that, a change to the intent would be a new change.
- **D2 — Contracts in delta specs.** `plan-format` expects contracts: interfaces, data shapes and
  API signatures, which usually need code blocks. The `prose` format forbids code blocks. Should
  we add a required **Contracts** section with a new `technical` format (prose plus fenced code
  blocks and tables), written by the agent and commentable by the user, like Current behaviour?

## Confirm while building

8. **Markdown round-trip.** The rich editor's serialiser must produce exactly the canonical
   markdown the validator expects. Golden tests per section format (12).

## Later versions

- Research sub-agents with read-only web access and a Research document (Q41).
- A CLI with file input for the agent, if the scripted sessions call for it (Q63).
- More than one human per workspace, and per-viewer presence (Q6).
- A graph view of the intent → requirements → delta specs chain.
