# Drafting workspace for Legion — spec

A drafting workspace **inside the Legion orchestrator** (`github.com/mr-miles/orchestrator`). A
non-technical user and a Claude Code agent take an idea from a one-line goal to an **intent**,
**requirements** and **spec/delta specs**. The agent interviews the user (grilling) and asks
rather than assumes; the documents render and fill in as they go. Every document follows one
schema, which is validated on every write, drafts included. Finalise publishes into Legion's
document store, and Legion's workflow continues from there.

This bundle is for the engineer or agent implementing it. It covers the explore/spec/design part
of Legion; delivery (build) is unchanged.

| # | File | What it settles |
|---|------|-----------------|
| 00 | `00-decision-log.md` | Every decision from the grilling session, with its id |
| 01 | `01-product-brief.md` | Who it's for, the experience, principles, scope |
| 02 | `02-architecture.md` | The drafting component in the controller, responsibilities, flows |
| 03 | `03-legion-integration.md` | Every change to Legion: intent stage, H-0, the drafting hold, roles, drafting turns, publish, Reopen as a replan, feedback, identity |
| 04 | `04-schema-format.md` | Extended markdown rule format: sections, ids, references, repeats, valid vs complete |
| 05 | `05-document-schemas.md` | Intent, requirements, spec, delta spec, interview, feedback and supporting documents |
| 06 | `06-draft-model.md` | Stages and their states, documents, sections, write permissions, locks, guards, progress, schema versions, publishing |
| 07 | `07-drafting-tools.md` | The agent's `/drafting/mcp` tools and errors |
| 08 | `08-interview.md` | Questions, answers, waking, comments, and the agent skills (grilling + drafting-protocol) |
| 09 | `09-ui-spec.md` | The UI in Legion's shell |
| 10 | `10-activity-and-history.md` | Change log, highlights, undo, the published activity history |
| 11 | `11-browser-api.md` | REST and SSE for the browser |
| 12 | `12-tech-choices.md` | Libraries, and what not to use |
| 13 | `13-implementation-plan.md` | Milestones with acceptance criteria |
| 14 | `14-open-items.md` | What was checked in Legion's code, the review findings and where they were fixed; later versions |
| — | `examples/` | Rule files (`schemas/`), a worked intent, requirements, delta spec, interview, and a drafting session transcript |
| — | `skills/` | Agent skills to install in Legion's `assets/skills/`: `drafting-protocol.md` (ours) and `grilling.md` (upstream, verbatim, MIT) |
| — | `reference/claude-docs-editing-guide.md` | Claude Docs' own editing guide, kept verbatim as the benchmark for an acceptable output (see `reference/README.md`) |

## Decisions at a glance

1. **Inside Legion.** A separate component in the controller process, written in Python, with
   its own tables and tools. The UI uses Legion's shell: a Drafts entry in the left-hand menu and
   a Drafts tab per change.
2. **Three stages.** Goal → intent (signed H-0 by the user) → requirements (H-1) → spec/delta
   specs (critique, H-E1). Each stage is explore or draft-first.
3. **Drafts are separate from the published record.** Drafts have section locks, rich editing
   and history. Finalise publishes a new version into Legion's document store.
4. **One schema per document type, everywhere.** Valid on every write; complete to publish.
5. **Legion owns turns.** Drafting tickets are held out of normal runs while the user drafts.
   User answers and comments wake the agent with a resumed session turn that isn't an attempt;
   only the publish run after Finalise is. The agent posts everything the user sees through
   drafting tools.
6. **Ask, don't assume.** Gaps become Interview questions. A recommendation is pre-selected only
   when something the person said supports it, and needs an explicit Agree.
7. **Feedback goes back to its stage.** Later agents, the critic and sign-offs write feedback
   into the document store; the stage it concerns is relaunched (reopened if needed) and its
   agent takes it to the user.
