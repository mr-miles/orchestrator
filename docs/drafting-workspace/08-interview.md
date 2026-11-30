# 08 — Interview

The interview is how the agent finds out what the user means instead of assuming it. It follows a
grilling approach (§ Grilling skill brief), adapted for non-technical users and for the document
paradigm: questions are a **document**, not chat messages (Q7, Q14).

## The `interview` draft

One `interview` draft per change, shared by all stages (06). Each question is a **section**
keyed `Q-n`, so it has the same locking, history and comments as any other section. Content is
JSON, validated against the `interview` schema (05) on every write (Q37). Ids are assigned by the
drafting component, are unique, and are never reused (QI6).

```jsonc
{
  "id": "Q-12",
  "stage": "intent",                       // intent | requirements | spec
  "title": "Who closes the month today?",
  "body": "Plain-language question, one or two short paragraphs.",
  "kind": "single_choice",                 // single_choice | multi_choice | free_text | confirm | form
  "options": [{"value": "ops_lead", "label": "The finance ops lead", "description": "…"}],
  "allow_other": true,                     // adds "Something else…" with a text box
  "fields": [],                            // form only: [{key, label, kind: text|long_text|number|choice, options?, required?}]
  "recommendation": {
    "answer": {"value": "ops_lead"},       // same shape as an answer value: value | values | text | fields
    "why": "You mentioned they own the close checklist."
  },
  "depends_on": ["Q-9"],                   // optional context: the answers this follows from (T3)
  "sections": [                            // sections this question informs (Q14)
    {"doc": "intent", "section": "who", "incorporated": false}   // true once the answer is worked in (Q29)
  ],
  "status": "open",                        // open | settled | out_of_scope | withdrawn
  "not_sure": false,                       // user pressed "Not sure"; stays open (Q15)
  "answer": {                              // present once settled
    "value": {"value": "ops_lead", "other_text": "…"},   // value | values | text | fields, + other_text
    "agreed_with_recommendation": true,
    "by": "human:miles", "at": "2026-11-30T14:03:11Z"
  },
  "raised_by": {"kind": "explorer"},       // explorer | intake | planner | critic | comment | signoff | publish; ref = thread, gate or "playback"
  "note": null,                            // reason when withdrawn or put out of scope
  "asked_at": "…", "settled_at": "…"
}
```

The exact JSON Schema is `examples/schemas/interview.json`.

`depends_on` is **optional context** (T3): the earlier questions this one follows from. The card shows
it ("Follows from your answer to Q-4"). The agent asks a question only once its prerequisites are
settled, so no question waits. Validity rules (valid level): ids unique, `depends_on` refers to
existing questions, no dependency cycles, the recommendation fits the kind and options, and the
`answer` shape fits the kind. Only users write `answer` and `not_sure`; only the agent writes the
rest (07).

## Layout and answering (Q19, Q20, Q15)

The Interview shows two groups, with no round numbers (T3: there is no "Waiting on" group):

| Group | Contains | User can |
|-------|----------|----------|
| **Open now** | open questions | answer, Agree, Not sure |
| **Settled** | settled, out-of-scope and withdrawn questions, newest first, with the answer | Change answer (reopens it) |

- A recommendation, when there is one, is **pre-selected**, but it doesn't count as an answer until
  the user clicks **Agree**, or changes the selection and clicks **Confirm**. Nothing is assumed (Q20).
- A question has a recommendation **only when something the person said supports it**, or when it
  is stated plainly as a common default. Without grounds, nothing is pre-selected and the person
  answers in their own words (T2). A new idea the agent wants to raise is asked about on its own
  first ("Is X part of this?"), never slipped in through an option label.
- **Agree with all remaining** agrees to every untouched Open-now question **that has a
  recommendation**, after a confirmation listing them. Questions without one stay open.
- **Not sure** keeps the question open, sets `not_sure`, and tells the agent. The agent may reword
  it, split it, or carry it to a later point. At Finalise every question of the stage must be
  settled or explicitly marked **out of scope** (Q32).
- Each question shows its `why` in small text, and chips for the sections it informs.

## When answers reach the agent (Q15, Q21, Q36)

Answers are saved as they are given; there is no "Send answers" step. The agent is woken by the
drafting component (through Legion, 03) when any of these happens:

- about **30 seconds** pass with no further answer,
- the user leaves the Interview,
- the user clicks **That's all for now**.

Answers given while the agent is working queue up for its next turn; a turn is never interrupted.
The wake message (03) lists the answers, comments and user edits since the agent's previous turn.

## Questions and sections (Q14, Q29, Q31)

Questions live only in the interview. Sections **link** to the open questions relevant to them, so
a user reading a document sees what is still undecided there.

1. The agent asks a question with `sections` set. Those sections show it as a focus chip under
   their content ("Open question: Who closes the month today?"), linking to the question.
2. The user answers. The chip changes to "Answered — the agent will add this".
3. The agent works the answer into the text, then calls `question_incorporated(id, sections)`.
   The links go; the answer remains in Settled and in `supporting/decisions.md`.

A section linked to an open or answered-but-not-incorporated question has status `open`, not
`done`, and holds up progress and Finalise (06).

## Explore and draft-first (Q3, Q55)

The mode is chosen per stage and can be switched at any time.

| | **Explore** | **Draft first** |
|--|-------------|-----------------|
| Start | asks the first frontier of questions; writes nothing it hasn't been told | drafts every section from the goal and earlier stages straight away |
| Gaps | asked as questions before anything is written | written as **pre-filled questions** linked to the section, with the agent's guess as the recommendation |
| Sections | contain only what the user has said or agreed, with open questions listed underneath (Q3) | contain the draft; anything uncertain is linked to a question, not written as fact |
| Typical use | a new idea | a well-understood change, or a technical stage |

In both modes the rule is the same: **the agent asks rather than assumes**. Legion's intake
practice of writing `— assumed: <default>` is retired (Q37).

## What each stage asks (T1)

| Stage | Asks about | Doesn't ask about |
|-------|------------|-------------------|
| **Intent** | **Problem definition**: what the person knows that's relevant to the intent's sections (the problem today, why now, who's affected and how, the outcomes they want, scenarios as they live them, scope, success measures, and constraints such as budget, systems to keep, rules and deadlines) | How it should work: rules, timings, channels, tools, data, who maintains what. These are noted for later stages |
| **Requirements** | What must be true, proposed by the agent from the intent; the person confirms or corrects | Implementation |
| **Spec** | Behaviour and acceptance criteria the person can recognise; the agent writes the technical sections | — |

Why: in the first test round, half the answers to solution-design questions were made up by the
simulated user, who had no real view and agreed with whatever was pre-selected. So the
recommendations, not the person, wrote the intent. In later stages the agent proposes and the
person reacts, and that's where a non-technical person's agreement means something.

**No fact is lost.** Every fact the person states (numbers, names, systems, limits, people, dates,
exclusions) goes into a fact ledger in the agent's notes, with its source, and into a section of
the stage's documents. Before the play-back the agent checks the ledger against the documents. If
the person's own edit removed a fact, the agent asks where it belongs rather than putting it back.
The details are in `skills/drafting-protocol.md`.

## Comments (Q16, Q25)

The user selects text in any document (read-only ones included) and comments. The anchor stores
the document, section, quoted text and some surrounding text; if the text later changes, the
comment falls back to the whole section. A new comment wakes the agent (same triggers as answers,
but without the 30 s wait). The agent:

| Comment is… | Agent |
|-------------|-------|
| a question ("what does reconciliation mean?") | answers in the thread (`comment_reply`); may add a Terms entry |
| a clear correction ("it's 3 days, not 5") | makes the edit and says so in the thread |
| anything needing a decision | asks an Interview question (`raised_by: {kind: comment, ref: <thread>}`) and links it from the thread |

## Questions raised later (Q54, Q39)

When intake, the planner or the critic needs something only the user can decide, or a decision
owner rejects a stage at sign-off, the question goes into the interview of the relevant stage
(`raised_by.kind`: `intake`, `planner`, `critic` or `signoff` with the gate as `ref`). It does not go to Legion's operator
inbox. Answering it reopens that stage's draft; the next Finalise publishes a new version, and
the waiting ticket is retried with it.

## Play-back before Finalise

Before a stage can be Finalised, the agent posts a short **play-back** as the stage's last
question: a `confirm` question summarising, in plain words, what the documents now say and what
was decided ("Here's what we've agreed for the intent: … Is that right?"). Finalise stays
disabled until the user agrees. If they answer No, the agent asks what is wrong. This is the
grilling rule: don't act until the user confirms you share an understanding.

## Agent-facing guidance: the skills

The agent loads two skills (03 § 2). Their benchmark for depth and concreteness is
`reference/claude-docs-editing-guide.md` (Q66).

- **`grilling`**: the upstream skill **verbatim**, `skills/grilling.md`. It is copied from
  `mattpocock/skills` at commit `7739eae`, under the MIT licence in `skills/grilling.LICENSE` (Q65).
  It is the method: a design tree of decisions; the frontier (decisions whose prerequisites are
  settled) asked as one round; a recommended answer per question, worded so "yes" accepts it;
  facts found by the agent; done when the frontier is empty and the user confirms a shared
  understanding. We don't rewrite it. When upstream changes, we review the diff and update the
  pinned copy deliberately.
- **`drafting-protocol`**: our skill, `skills/drafting-protocol.md`, written in full in the style
  of the reference guide. Its § 3 maps grilling's chat mechanics onto this workspace, and that
  mapping **replaces** the chat format grilling describes (numbered ❓/➡️ markdown):

| Grilling | In the workspace |
|----------|------------------|
| a round, numbered | one `questions_ask` call with the whole frontier, at most about 5 questions; ids `Q-n` assigned |
| ➡️ recommended answer | `recommendation {answer, why}`, only when grounded in what the person said (T2); pre-selected; counts only on **Agree** (Q20) |
| wait for answers | end the turn; answers wake the agent (Q21, Q36) |
| a dependent question goes in a later round | not asked until its prerequisites are settled; `depends_on` names them as context on the card (T3) |
| facts via a sub-agent | the agent reads the repository, earlier stages and notes itself, or starts a sub-agent (Task); findings go in `notes`; no web access in v1 (Q41) |
| done when the frontier is empty, and the user confirms | the play-back `confirm` question; Finalise waits for it |

The skill also covers what grilling doesn't: tone for non-technical users (plain words, no ids
or jargon in questions, "Not sure" is a fine answer), linking questions to sections, working
answers in, locks and conflicts, comments, draft-first mode, publishing and every refusal.
