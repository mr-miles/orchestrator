# 05 — Document schemas

The document types drafted in the workspace. The exact rule files are in `examples/schemas/`
(in the format of 04). Once accepted, they move to Legion's `assets/schemas/`. There is **one
schema per type**, used for drafts and for the document store (QR2).

The documents form a **linked chain** (Q51): every requirement cites intent items, every delta
spec belongs to one requirement, and acceptance criteria cite the intent scenarios they check.
Every link is a typed `item_ref` (04), so it can be checked and followed with one click.

```
intent.md ──(O-, S-, IN- ids)──▶ requirements.md (REQ-n · From) ──▶ specs/REQ-n.md (AC-n · scenarios)
     ▲
     └── sources ◀── selection.json (design-review only)
```

## Intent (`tickets/intent/intent.md`, schema `intent`)

A structured version of the change description (Q46, QI2). It is **problem definition, not solution
specification** (T1): it records what the person knows (the problem, who it affects, outcomes,
scenarios, scope, success and constraints) and every fact they state. How the change should work
is settled in the requirements and spec stages.

| Section | Key | Required | Format | Ids / refs | Guidance (abridged) |
|---------|-----|----------|--------|-----------|---------------------|
| Summary | `summary` | yes | prose | | What the change is, in two or three sentences a stranger would understand |
| Why | `why` | yes | prose | | The problem today and why it matters now |
| Who it affects | `who` | yes | list | | Each kind of person or team, and how it touches them |
| Outcomes | `outcomes` | yes | list | `O-n` | What is different when it's done, in the user's terms |
| Scenarios | `scenarios` | yes | list | `S-n` | Concrete situations: "When X happens, Y should…" |
| In scope | `in_scope` | yes | list | `IN-n` | What this change includes |
| Out of scope | `out_of_scope` | yes | list | `OUT-n` | What it explicitly does not include |
| Success measures | `success_measures` | yes | list | `M-n` | How we'll know it worked |
| Constraints | `constraints` | no | list | | Deadlines, policies, systems it must work with |
| Terms | `terms` | no | table `Term` \| `Meaning` | | Words with a specific meaning here |
| Sources | `sources` | no | list | `item_ref → selection` | The findings this change was started from (design-review) |

Completeness: in the design-review workflow, every selected finding must appear in `sources`
(replaces G-DR4, QR2d).

## Requirements (`tickets/intake/requirements.md`, schema `requirements`)

Repeating blocks, one per requirement (QR1):

```markdown
# Requirements

## REQ-1 — Match invoices to purchase orders automatically

### Statement
When an invoice arrives, the system matches it to its purchase order without manual entry.

### From
- O-1
- S-1

### Priority
Must
```

| Part | Format | Notes |
|------|--------|-------|
| `REQ-n` block | repeat, min 1 | id assigned, never reused; title after ` — ` |
| Statement | prose, required | one requirement, testable, in plain words |
| From | list, required, `item_ref → intent (outcomes, scenarios, in_scope)` | why this requirement exists |
| Priority | choice `Must` / `Should` / `Could`, required | |
| Notes | prose, optional | |
| Deferred (fixed section, after the blocks) | list, optional, `item_ref → intent (outcomes, scenarios, in_scope)` | items consciously not covered; each needs a ` — reason` note |

Completeness rule `covers`: every outcome, scenario and in-scope item of the intent is cited by
some requirement's **From** or listed under **Deferred** (QI3).

This schema is stricter than Legion's current `requirements` rule, but it still satisfies the
`REQ-<n>` pattern. It applies in every workflow, because every change now has an intent (QR2a).

## Risk (`tickets/intake/risk.json`, schema `risk`)

Unchanged: twelve signals scored 0–3 with a rationale. Written by the agent; read-only to the
user with comments (Q40, Q59). The workspace shows a plain summary: "This touches payments, so it
will get extra checks."

## Spec overview (`tickets/design/spec.md`, schema `spec`)

Currently free markdown in Legion (`markdown`). `plan-format` calls it "the overview tying [the
delta specs] together". Its sections follow the `architect-planner` soul's list of what the spec
covers (D2):

| Section | Required | Format | Author |
|---------|----------|--------|--------|
| Overview | yes | prose | explored with the user, or drafted first |
| Contracts | no | technical | agent: contracts shared by several requirements |
| File placement | yes | list | agent |
| Data and control flow | yes | technical | agent: happy, null, empty and error paths |
| Compatibility | yes | prose | agent |
| Failure modes | yes | list | agent |

The user can comment on every agent-authored section (Q59).

## Delta spec (`tickets/design/specs/REQ-n.md`, schema `delta-spec`)

One per requirement. The file name ties it to its `REQ-n` (Q51). Legion's three required headings
are kept, now with formats (QR3):

| Section | Required | Format | Written by |
|---------|----------|--------|-----------|
| Current behaviour | yes | prose | the agent, from the repository (`author: agent`); the user can comment |
| Change | yes | prose | explored with the user, or drafted first |
| Contracts | yes | technical | the agent: API and type shapes, status codes, error shapes, field names, in whatever notation fits (a type, an OpenAPI fragment, a table). Implementers and reviewers hold builds to it exactly (D2) |
| Acceptance criteria | yes | list, `AC-n` | explored with the user |
| Scenarios checked | no | list, `item_ref → intent (scenarios)` | which intent scenarios these criteria prove |

References live only in `item_ref` lists (QR2b), so the scenario links sit in their own section
rather than inside each criterion's text. See `examples/schemas/delta-spec.json` for the exact
choice.

## Oracle, environment, tickets

Unchanged Legion JSON schemas. Written by the planner; read-only to the user with comments (Q59).

## Interview (`tickets/<ticket>/supporting/interview.json`, schema `interview`)

A JSON Schema document: the questions of a stage with recommendations, answers, dependencies and
section links. The model is in 08, the schema is `examples/schemas/interview.json`. A
`questions.md` checklist is generated from it at publish, so Legion's G-I3 holds (Q37).

## Supporting documents

Free markdown (`markdown` schema), published under `tickets/<ticket>/supporting/` (06 §
Publishing, Q30, Q61): `decisions.md`, `comments.md`, `notes.md`, `activity.md`.

## Bindings

Additions to `assets/schemas/bindings.yaml`, placed before the catch-alls:

```yaml
- {pattern: "tickets/*/intent.md", schema: intent}
- {pattern: "tickets/*/supporting/interview.json", schema: interview}
- {pattern: "tickets/*/supporting/*.md", schema: markdown}
- {pattern: "tickets/*/spec.md", schema: spec}          # was markdown
# requirements.md and specs/REQ-*.md keep their bindings; their schemas are extended
```

Drafts are bound by **document type**, not by path: `DraftDoc.schema` is set when the draft is
created and must equal the schema that the published path will be bound to.
