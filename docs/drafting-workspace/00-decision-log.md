# 00 — Decision log

Decisions from the grilling session with the product owner, 30 Nov 2026. These replace the original
`11-open-questions.md` (not kept in the repo). Ids are as asked; gaps
are questions that were withdrawn or merged. Where the owner changed or refined a recommendation,
the answer records their version.

## Product and interview

| # | Decision |
|---|----------|
| Q3 | Documents form during the session, but only from what the user has said. Each section shows what's known, with its open questions linked underneath. **The agent asks rather than assumes.** |
| Q6 | v1 is one person plus the agent. |
| Q7 | Stick with the document paradigm. Question batches are forms in a document, with recommendations pre-selected and editable. |
| Q8 | Users can't enter anything that fails the schema. No raw markdown editing. |
| Q14 | Questions live in the **Interview** document. Sections link to the relevant open questions, which gives the reader a focus. |
| Q15 | Answers are sent as the user gives them; there is no "Send answers" button. |
| Q16 / Q25 | Comments on selected text are core in v1 and wake the agent. It answers questions ("what does X mean?"), makes clear fixes, and turns anything needing a decision into an Interview question. |
| Q17 | An activity feed is useful. Questions about the documents are asked as comments. |
| Q18 | Incomplete is fine, and good, because it drives a progress bar. |
| Q19 / Q20 | (Amended by T2, T3.) The Interview shows Open now / Waiting on / Settled. Every answer is an explicit Agree (or change + confirm), and "Agree with all remaining" is available. |
| Q21 | The agent wakes after about 30 s with no new answer, when the user leaves the Interview, or on "That's all for now". Answers queue while it works. |
| Q26 / Q31 | Progress bar per document, plus overall. A section is done when it's filled and linked to no open questions. |
| Q29 | Sections link to relevant open questions. Once a question is answered, the agent works the answer into the text and removes the link. No provenance map. |
| Q32 | Finalise is blocked while any section links to an open question or a schema check fails. Unlinked open questions are answered or put out of scope. |
| Q46 | Three stages: **intent** (a structured version of the user's change description), **requirements**, **spec/delta specs**. |
| Q51 | The intent is one document. The linked set is intent → requirements → delta specs. |
| Q55 | Per stage, the user chooses explore or draft-first and can switch at any time. Draft-first turns gaps into pre-filled questions, not assumptions. |
| Q56 | One workspace for all stages. Earlier stages are read-only until reopened; reopening flags later stages. |
| Q57 | H-0 is signed by the user; H-1 and H-E1 by decision owners. The same user can drive all three stages. Oracle, environment and tickets are written by the agent by default. |
| Q59 | Oracle, environment and tickets are read-only with comments. No plans for JSON hand-editing. |
| QL1 | Soft section locks: a user editing a section blocks agent writes to it, with automatic expiry. Version guards stay underneath. The model is Claude's artifact editing. |

## Architecture

| # | Decision |
|---|----------|
| Q1 / Q27 | The real schemas are in `github.com/mr-miles/orchestrator` (`assets/schemas/`). There is no intent schema there, so it was designed in this session (QI*). |
| Q2 / Q28 | Only finalised, valid sets are published, together with supporting documents (Interview, comments, …). The split into final/supporting is useful but not essential. The output has a package schema. |
| Q4 | All scratch and working material goes through the drafting tools. Files in the sandbox are temporary. |
| Q5 / Q11 | The loop is Claude Code. We can add tools, skills and sub-agents, but not change the loop. |
| Q9 | Sandboxes are stopped after inactivity and started only when the user is being interviewed or comments. |
| Q10 | The network allows the model provider and Legion's endpoints only. |
| Q22 | The MCP setup is already configured in the orchestrator. |
| Q23 | Built-in file, shell and web tools are allowed where useful. A CLI or in-sandbox stdio MCP is acceptable if it's easier for the agent. |
| Q24 | Resume the Claude Code session, falling back to a fresh start from the workspace. |
| Q30 | Raw history and transcripts aren't published; Legion already captures them from sandbox runs. |
| Q33 | The orchestrator is `github.com/mr-miles/orchestrator`. The focus is the explore/spec/design part of the process, not build. |
| Q34 | Explore outputs an **intent**, which the rest of the workflow uses. Similar exploring applies to the plan phase. |
| Q35 | Drafts **don't** live in Legion's document store. They have their own tools, section locks, rich editing and activity history. Acceptance publishes to the document store. |
| Q36 | User answers and comments trigger a resumed session turn, not BLOCKED. The agent never waits for an answer. |
| Q37 | `interview.json` is strictly validated and lives in the drafts. `questions.md` is generated from it. No "assumed" answers. |
| Q41 | Web research via read-only research sub-agents, with findings in a Research document. **Later version.** |
| Q42 | Drafts are edited through a dedicated drafting service and its own tools, not Legion's `docs_*`. |
| Q43 | The drafting service is a separate component **inside the controller process**. |
| Q44 | At Finalise the agent publishes with `docs_write` and reports through the normal guards, and then the workflow continues. |
| Q45 / Q58 | Drafts are always where editing happens. Finalise publishes a **new version in the document store**, and the sign-off signs that version; a rejection reopens the draft. |
| Q47 | Python backend, matching Legion's stack. The frontend uses Legion's React stack. |
| Q48 | `/drafting/mcp` on Legion's agent listener, for drafting roles only. A CLI or stdio MCP stays an option. |
| Q49 | Legion owns sandboxes **and turns**; it wakes the agent and reports back. |
| Q50 / Q64 | Legion's existing shell: a Drafts entry under Workloads in the left-hand menu, plus a Drafts tab in each change. |
| Q54 | (Amended by R3.) Questions raised later by intake, the planner or the critic come back to the workspace as Interview questions. |
| Q60 | Everything the user sees comes through the drafting tools. Legion reports only turn state and progress. |
| Q61 | Each publish includes a plain-language activity history of the drafts. |
| Q62 | The controller is the only validator. Browser editors restrict input from the same definitions. |
| Q63 | **MCP only** (decided 4 Dec 2026, after M7). No CLI with file input, no stdio MCP. 643 writes over five scripted sessions: 2.6 % content-trouble refusals, at most 2 attempts in a row, nothing given up. The one escaping artefact (prose describing `&lt;`) was markdown semantics, not transport; the drafting skill now says to write characters, not entities, and to put markup in code spans (15 § Results). |

## Schema

| # | Decision |
|---|----------|
| QI1 | Extend Legion's markdown rule files with `sections`. Structured markdown over JSON, because it's easier to read and review. |
| QI2 | Intent sections: Summary, Why, Who it affects, Outcomes, Scenarios, In scope / Out of scope, Success measures (required); Constraints, Terms (optional). Sources was added by QR2d. |
| QI3 | List items carry stable ids; requirements cite them; coverage is checked in both directions. |
| QI4 | `goal` is the user's first description; intake works from the published intent; the intent's Summary is what's displayed. |
| QI5 | Tables declare fixed columns (required/optional) and `min_rows`; the editor allows only those columns. |
| QI6 | `item_id` prefixes, assigned by the editor, unique and never reused. |
| QR1 | Requirements are repeating `REQ-n` sections with Statement, From, Priority and Notes. |
| QR2 | **One schema per document type**, validated on every write, drafts included. Nobody can store an invalid document anywhere. |
| QR2a | Every change goes goal → intent. The goal may reference findings or other documents, but they all lead to an intent. Requirements cite only the intent. |
| QR2b | References exist only as typed reference lists (`item_ref`), with a picker in the editor. Not a general refs mechanism. |
| QR2c | **Valid** (every write) and **complete** (to publish) are separate levels in one schema. |
| QR2d | The intent has a Sources list (`item_ref → selection`); design-review coverage moves into the intent's completeness check; G-DR4 is retired. |
| QR3 | Delta specs: Current behaviour (written by the agent from the repo), Change, and Acceptance criteria (`AC-n`) linked to intent scenarios. |

## Agent guidance

| # | Decision |
|---|----------|
| Q65 | Use the upstream `grilling` skill **verbatim**; we don't write our own. It's pinned at a commit, MIT-licensed, and its licence ships with it (`skills/grilling.md`, `skills/grilling.LICENSE`). Our `drafting-protocol` skill maps its chat mechanics onto the workspace. |
| Q66 | `reference/claude-docs-editing-guide.md` is kept verbatim as the benchmark for acceptable agent-facing guidance. The `drafting-protocol` skill, the drafting tool descriptions (07) and the interview guidance (08) are held to its standard. |

## From checking Legion's code (1 Dec 2026)

| # | Decision |
|---|----------|
| D1 | Reopen is allowed only until delivery starts. After that, a change of intent is a new change. |
| D2 | `plan-format` names contracts but fixes no format. Every delta spec gets a required **Contracts** section in a new `technical` format (markdown with code blocks, tables and `###` headings), written by the agent and commentable by the user. `spec.md` sections follow the `architect-planner` soul: Overview, Contracts (shared), File placement, Data and control flow, Compatibility, Failure modes. |

## From the first interview test (1 Dec 2026)

| # | Decision |
|---|----------|
| T1 | The intent stage is **problem definition, not solution specification**. The agent asks only what the person knows that's relevant to the intent's sections. Solution-design questions go to the requirements and spec stages. **No fact the person states is lost**: a fact ledger is checked before the play-back. |
| T2 | A question has a pre-selected recommendation **only when something the person said supports it**, or when it is stated plainly as a common default. Otherwise nothing is pre-selected; this amends Q20. A new idea the agent wants to raise is asked about on its own first, never slipped in through an option label. |
| T3 | The Interview has two groups, **Open now** and **Settled**. The "Waiting on" group is dropped, which amends Q19, because the agent asks a question only once its prerequisites are settled. `depends_on` is optional context shown on the card ("Follows from your answer to Q-4"). |

## From the fresh-eyes review (1 Dec 2026)

A review checked the spec against Legion's code and found 23 problems (3 blockers, 14 major, 6
minor; 14 lists where each was fixed). These three needed the owner's decision.

| # | Decision |
|---|----------|
| R1 | **Drafting tickets are held** (new ticket status `drafting`) until the user presses Finalise, so Legion never starts an unattended run on them. Only the publish run is an attempt, and only a publish that fails Legion's checks uses one. A sign-off rejection or critic rework sends the stage back to drafting without counting as an attempt (03 § 2). |
| R2 | **v1 accepts Legion's existing trust model**: one trusted person, a self-declared `approver` name, no login (Q6). `requester`, H-0's signer and actor ids are records of who acted, not access control. Authenticated identity is a later version (03 § 8). |
| R3 | **Feedback is captured in the document store, and its stage is relaunched.** Intake, the planner, the critic and sign-off rejections write `feedback` documents. The stage they concern is relaunched (reopened as a replan if it was accepted, subject to D1); its agent reads the feedback, reopens the interview with the user, and adjusts the document. Other agents never write into another stage's interview. Amends Q54 (03 § 7, 08). |
