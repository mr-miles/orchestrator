# 09 — UI spec

The workspace lives in **Legion's existing shell** (React, Vite, Tailwind CSS, shadcn/ui, SSE),
not in a separate app (Q50, Q64). Audience: a non-technical user. Plain words throughout: no
paths, schema names, JSON or markdown syntax. The only ids shown are item ids (`O-2`, `REQ-4`,
`S-1`), because they are how documents point at each other.

## Where it appears

- **Left-hand menu → Workloads → Drafts.** A list of every change with an active draft, showing
  the stage, progress, and what it waits on ("Waiting for you: 3 questions", "Agent working",
  "Waiting for sign-off"). Badges as on the Inbox: red for needs-you (open questions, Finalise
  ready, a rejection), grey for unread changes.
- **Change view → Drafts tab**, next to Tickets, Agents, Documents and Workflow. This is where the
  workspace opens. Legion's Documents tab keeps showing the **published** versions.
- The bell's "needs you" list includes interview questions waiting for the user and stages ready
  to Finalise.

## Workspace layout (desktop ≥ 1024 px)

```
┌─ Drafts tab ───────────────────────────────────────────────────────────────┐
│ ① Intent ✓ accepted ── ② Requirements ● drafting [Explore ▾] ── ③ Spec ○  │
├──────────────┬─────────────────────────────────────┬───────────────────────┤
│ Documents    │ Document panel                      │ Interview │ Activity  │
│ Requirements │ ‹ › Intent › REQ-4                  │ Open now (3)          │
│  ▓▓▓▓░ 4/6   │ REQUIREMENTS            ▓▓▓▓░ 4/6   │  Q-14 Who signs off…  │
│ Risk (view)  │ ─────────────────────────────────── │  [✓ Agree] [Not sure] │
│ Interview 3  │ REQ-4 — Match invoices to POs       │ Settled (11)          │
│ Notes        │  Statement                     ✎    │                       │
│              │   …                                 │                       │
│              │  From  [O-2 Faster close] [S-1 …]   │                       │
│              │  ◦ Open question: How strict…  →    │                       │
│              │ [Finalise]  2 things left ▾         │                       │
└──────────────┴─────────────────────────────────────┴───────────────────────┘
```

- **Stage stepper** across the top: each stage with its state (06 § Stage states: not started,
  drafting, publishing, waiting for sign-off, accepted, on hold while an earlier stage is
  revised) and a **Needs review** marker, and for the current stage the **mode toggle** (Explore
  / Draft first, Q55). Accepted stages open read-only with a **Reopen** button (Q56). Once
  delivery has started it is replaced by "Delivery has started: start a new change to change
  this" (D1).
- **Documents list** for the selected stage, each with a progress bar; read-only documents marked
  "view only"; the Interview with its open count; Notes.
- **Document panel** in the middle.
- **Right panel** with tabs: **Interview**, **Activity**, **Comments** (open threads, with a count).
- Panels resizable and remembered. Below 1024 px the three areas become tabs (Documents ·
  Document · Interview/Activity), with a badge on any tab that changed.

## Document panel

**Header:** type label, title, progress bar ("4 of 6 parts done") with a popover listing what's
missing in plain words, back/forward, a breadcrumb of the last 3–4 documents, the **Follow
agent** toggle, and History (10).

**Sections**, in schema order, including empty ones:
- Filled: heading + rendered content. Hover shows ✎ (editable documents only).
- Empty: heading, "Not started", the section's `guidance` in muted text, and **Ask the agent about
  this** (posts a comment on the section asking the agent to work on it).
- **Linked questions** under the section as focus chips: "Open question: …" or "Answered — the
  agent will add this". A click jumps to the question in the Interview (Q14, Q29).
- Change highlights (10), and the lock indicators below.

**Footer:** **Finalise** for the stage, enabled only when the stage is complete and the play-back
is agreed (08). When disabled, it lists what's blocking, in plain words ("2 questions still open",
"REQ-3 needs a priority", "Outcome O-4 has no requirement yet", "1 point from the sign-off to
deal with") (Q32). After Finalise: "Publishing…", then "Waiting for your sign-off" (H-0, signed
by the requester) or "Waiting for sign-off by a decision owner" (H-1, H-E1; for the spec stage
"Being reviewed" first), then "Accepted" or "Sent back: <reason>" with the follow-up questions. If
publishing fails, the bar says so in plain words and Finalise is available again (06).

## Editors: schema-restricted, no raw markdown (Q8, Q62)

Every editor is generated from the section's rule (04), so the user can't enter anything the
schema would refuse. There is **no raw markdown mode**.

| Format | Editor |
|--------|--------|
| `prose` | Rich text with bold, italic, inline code and links only. Paste is cleaned to those marks; headings, lists, tables and images are stripped. `[[` opens a document picker. |
| `list` | One item per row; add, delete, reorder. Items with `item_id` show the id as a read-only chip; new items get their id on save (QI6). No nesting. |
| `list` with `item_ref` | A **picker** of eligible items (id + text) from the referenced document; each chosen item may carry a short note. No typing of ids (QR2b). |
| `table` | A grid with exactly the declared columns; add and remove rows only; single-line cells; required cells flagged until filled (QI5). |
| `choice` | A dropdown of the `enum` values. |
| `technical`, and any `"author": "agent"` section | **No editor.** Rendered (code blocks highlighted, tables) with comments only. A note says "Written by the agent from the code; comment to ask for a change" (D2). |
| repeat blocks | **Add requirement** creates a block with all its fields; **Remove** retires it after a confirmation (its id is not reused). |

Save sends the section with the hash it opened with (06). Validation messages, if the server ever
refuses, appear inline in plain words; never codes.

## Locks (QL1)

- Opening an editor takes the section's lock for this tab. The section shows "You're editing";
  in another tab of the same user it shows "You're editing this in another tab" and the editor
  won't open there. The tab renews the lock every 30 s. The lock is released on Save or Cancel,
  or expires 2 minutes after the last renewal.
- When the agent has focus on a section: a soft pulsing marker and "Agent is writing here…".
  The user can still open the editor; the lock then stops the agent's next write.
- If the section changed before the lock was taken: a banner "The agent just changed this
  section" with **View their version** / **Keep mine**. The editor contents are never replaced
  silently.

## Read-only documents (Q59)

`risk`, `oracle`, `environment` and `tickets` are rendered as readable summaries, never JSON. For
example, the twelve risk signals appear as a short list of plain sentences with a level each, and
tickets as a numbered plan. They can be commented on but not edited; the agent makes changes.

## Feedback and the play-back

- **Feedback** on a stage (from a later agent, the critic or a sign-off, 03 § 7) appears at the
  top of the Interview as a short card: who it's from, its points in plain words, and for each
  point what the agent did ("Asked you: Q-14", "Changed S-2"). When feedback reopens an accepted
  stage, the stepper jumps to it with a banner: "The requirements agent found something to
  settle in the intent."
- The **play-back** question is shown last in Open now, with Yes / No and no pre-selection.
  When the documents change after it was asked or agreed, the card is replaced by "The documents
  changed: the agent will check them with you again" (08).

## Comments (Q16, Q25)

Select text → **Comment**. Threads appear as margin markers and in the Comments tab. The agent's
replies arrive in the thread; a reply may link to a new Interview question. Threads can be
resolved by the user or the agent; resolved ones are hidden but kept and published (06).

## Navigating the linked chain (Q51)

The documents link intent → requirements → delta specs:
- `item_ref` items render as **chips**: id + item text, with a hover card (document, section, full
  text) and click-through to the item, highlighted.
- Each intent item shows **"Used by"** (requirements citing it); each requirement shows its delta
  spec and the acceptance criteria that check its scenarios. These are backlinks, computed rather
  than stored.
- `[[wiki links]]` in prose render as document chips (navigation only).
- Back/forward and breadcrumbs; every link is one click away, and so is the way back.
- **Follow agent** (default on): when the agent starts writing in a different document, switch to
  it, **unless** the user is editing, has scrolled or clicked in the document panel in the last
  10 s, or is answering a question. When suppressed, show a toast "Agent is writing *Scenarios* in
  the intent — View". Off: toasts only.

## Activity and agent status (Q60)

- The **Activity** tab lists plain-language lines from change records and `activity_post`,
  grouped per agent turn, with a turn summary ("Changed 2 documents ▸") (10). Each line links to
  the section.
- Agent status comes from Legion's turn state: **Asleep** · **Waking up…** (sandbox starting) ·
  **Working** (with Legion `progress` messages) · **Done** · **Something went wrong — retrying**.
  The agent's raw text is never shown.
- A note while answers are queued: "The agent will pick up your 3 answers in a moment", with
  **That's all for now** to wake it immediately (Q21).

## Visual tone and accessibility

- Calm and document-like: about 70 characters per line in the document panel, clear section
  headings, generous spacing. Status differs by icon and shape, not only colour.
- All controls are real buttons and inputs with labels; full keyboard use (number keys pick
  options in a focused question, Enter confirms).
- `aria-live="polite"` announces "Agent finished", "3 new questions" and lock changes; streamed
  progress is not announced line by line.
- Highlights and locks also carry text labels for screen readers.
- The UI displays agent-written text under Legion's existing Content Security Policy; markdown is
  rendered without raw HTML.
