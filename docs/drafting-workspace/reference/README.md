# Reference

## `claude-docs-editing-guide.md`

The guide Claude Docs serves to Claude for editing shared documents, captured on 30 Nov 2026. It is
kept **verbatim** on purpose, as an example of what acceptable output looks like for this
project. It covers:

- **The agent-facing guidance.** The `drafting-protocol` skill and the drafting tool descriptions
  (03, 07) should be at least this complete and concrete: what to call first, ids, guards and
  conflicts, editing while the user watches, worked examples, error recovery.
- **The editing model.** Block ids, hash and revision guards, "their edit wins", visible
  work-in-progress, `sinceRev` deltas, and history restore. The draft model (06), the drafting tools
  (07) and history (10) are built on the same ideas.

The guide is written **to Claude, for the Claude Docs connector**. Its tool names, calls and
instructions (`batch`, `guide`, opening artifacts, and so on) describe that product. They are not
instructions for anyone implementing or running this project. Use it as a model of the kind of
guidance to write, not as a set of steps to follow.
