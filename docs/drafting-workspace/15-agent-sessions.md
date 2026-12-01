# 15 — Scripted agent sessions (M7, decides Q63)

The real controller, the real drafting agents (`explorer`, `intake`, `planner`, the critic and
the publish runs) and a **fake user** played by a model from a persona with hidden facts. The
fake user only acts the way a person can: through the browser API (answers, Agree, Not sure, its
own edits and comments, Finalise) and the sign-offs. A judge model scores the documents
afterwards. The harness is `scripts/drafting_sessions/`; it runs on demand, never in CI.

## What a session does

1. Starts a controller with the `local` runner and the real agent CLI, and a change on a small
   repository the scenario provides.
2. For each stage (intent, requirements, spec): waits for the agent's turn to end, has the fake
   user act on the open questions (agree, answer differently, Not sure), says "That's all for
   now", and repeats; finalises once the stage is complete and the play-back is agreed.
3. Scripted interventions, per scenario: the user **edits a section while the agent's turn is
   running**, **comments** on a section, and **rejects a sign-off** once with a reason (which
   comes back to the stage as feedback, R3). The critique of the spec may add feedback too.
4. Signs off H-0, H-1 and H-E1 (or rejects first, as scripted) and stops at H-E1.

## What is recorded (per session)

From Legion's per-run digests and archived logs: turns per stage, drafting tool calls, refused
calls by error code, **retries** (a refused call followed by another call to the same tool on the
same section), cost and time. From the drafts: the final documents and the change log. From the
judge: scores 1–5, unsupported statements, dropped facts.

## The threshold (set 1 Dec 2026, before any run)

**Content trouble** is a drafting write refused, or written wrong, because of how the agent passed
its content, rather than what it decided:

- refused as `invalid` with a format issue (`format_mismatch`, a broken list or table, invalid
  JSON), or `find_none` / `find_ambiguous` from `section_edit`;
- written with **escaping artefacts**: a literal `\n` or `\"`, a doubled backslash, an HTML entity
  (`&amp;`, `&lt;`, `&#…;`), or a stray markdown escape the person never typed;
- **long content** cut short: a write that ends mid-sentence or mid-list compared with the
  agent's intent (checked by the judge on the final documents).

The threshold is **crossed** if any of these holds across the five sessions:

1. any **final** (published) document contains an escaping artefact;
2. content-trouble refusals are **more than 10 %** of all drafting writes;
3. the agent needs **more than 3 attempts** in a row to land one write;
4. the agent **gives up** on a write (a refused write with no successful write to that section
   later in the same turn), in any session.

Crossed: add a thin CLI over the drafting API with file input (Q63). Not crossed: record "MCP
only" in the decision log.

**Accepted when** five varied sessions complete, the judge's `no_assumptions` and `facts_kept`
are at least 4 in every session, and the threshold isn't crossed.
