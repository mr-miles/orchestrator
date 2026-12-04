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

## Results (2–4 Dec 2026): not accepted

Five scenarios (`invoice`, `rota`, `clinic`, `garden`, `returns`), two attempts. Attempt 1
found three Legion bugs and stopped every session; attempt 2 ran on the fixed code, and its
resumes found three more (and one in the harness). Two sessions ran through H-E1; three stopped in the spec stage, each
on a Legion bug that is now fixed. The tables are `scripts/drafting_sessions/report.py` over
attempt 2 (`.m7-runs/`, not committed).

| Session | Completed | Turns (intent / req / spec) | Questions | Writes | Refused | Content trouble | No assumptions | Facts kept | Agent cost |
|---|---|---|---|---|---|---|---|---|---|
| clinic | yes | 4 / 10 / 19 | 39 | 156 | 14 | 3 | **3** | **3** | $207 |
| garden | yes | 7 / 5 / 10 | 40 | 96 | 9 | 5 | 4 | 4 | $27 |
| invoice | no (spec stage) | resumed | 56 | 93 | 16 | 4 | – | – | $59 |
| returns | no (spec stage) | resumed | 62 | 164 | 7 | 3 | – | – | $59 |
| rota | no (spec stage) | resumed | 56 | 134 | 9 | 2 | – | – | $54 |

(Turns are counted since the last resume. The total agent spend across both attempts is about $550,
plus about $1 for the judge.)

**Acceptance fails on two counts:** only two sessions completed, and clinic scores 3 on both
`no_assumptions` and `facts_kept`. The problems are all in clinic's spec stage:

- it dropped two conditions the person attached to answers (Q-30, Q-33);
- a recommendation's reason credited the person with something they never said (Q-35);
- it invented business rules: UK-only mobile numbers, what happens to patients with no contact
  details, and a Linux-only file lock.

Garden passes, but its judge notes are similar in kind, only smaller: a correction applied late,
reasons dropped from requirement notes, and new behaviour added without asking.

### Threshold (Q63)

| Criterion | Measured | Result |
|---|---|---|
| 1. Escaping artefact in a published document | one sentence, garden `specs/REQ-1.md`: `shows it escaped ("&lt;", "&amp;")` | crossed, as written |
| 2. Content-trouble refusals over 10 % of writes | 17 / 643 = 2.6 % | not crossed |
| 3. More than 3 attempts in a row for one write | longest 2 | not crossed |
| 4. A write given up | 0 (4 refusals for *what* or *where* were not counted) | not crossed |

The one artefact is the agent *describing* HTML escaping in prose, without a code span.
Markdown renders the entities as `<` and `&`, so the sentence reads wrongly. The content
arrived exactly as the agent wrote it, so a CLI with file input would not have changed it.
**Decided (4 Dec 2026): it doesn't count; Q63 is "MCP only"** (00). The drafting skill (§ 2)
now tells agents to write characters rather than entities and to put markup they talk about in
code spans.

### Bugs found and fixed (in Legion and the drafting component)

1. G-W3 refused every spec overview: a new delta spec could not cite the signed requirements (the
   run's own resolver had no layered fallback).
2. A reused sandbox's git config kept the expired token, and the push failed with "could not read
   Username".
3. The local runner's MCP bearer expired mid-turn (300 s TTL; it now lasts as long as a run, in
   dev).
4. The critic's findings named `<shift_id>`; the feedback schema refused them as HTML, so the
   planner never heard the critique (rota). Feedback points now keep tag-like text as text.
5. A drafted plan whose scaffold work broke the scaffolder's work schema passed Finalise and was
   refused by G-P1 only after the stage froze (invoice, returns). The plan's work is now checked
   while drafting and at Finalise.
6. Finalise answered 500 when the stage's ticket wasn't drafting; it now answers
   `stage_readonly`.

7. Every call to the resolver agent failed in the resumed sessions, with a 401 from the token
   endpoint or a refused connection. The harness had loaded the controller before its start-up
   loaded it again, so two engines served each change. The stale one asked the resolver in
   sandboxes the controller didn't know, and wrote stale run records over the live ones.
   `Controller.load()` now keeps a change it has already loaded, and the harness doesn't load.

### Next

- Done (4 Dec): the drafting skill says conditions attached to answers are facts, and that a
  "You said" must point to its source. The planner's prompt says what the change does to people
  is the person's to decide, even in the spec, and that every earlier condition reaches the spec.
  The 1 Dec interview harness only covered the intent stage and is no longer around, so the
  rerun is the test.
- Rerun all five sessions on that code (about $300–500 and 3 hours, in parallel).
