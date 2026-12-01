"""The drafting tools' registered descriptions: everything the agent knows about them, with
the drafting-protocol skill. Spec 07 § Registered descriptions is the source; a test keeps the two
identical."""

DESCRIPTIONS: dict[str, str] = {
    'draft_overview': (
        "Call first in every turn. Stages (state, mode, progress), documents (status, progress), "
        "open questions, open comment threads, the workspace `rev`, and `since_last_turn`: every "
        "edit, answer, Not sure, comment, undo and stage event by the person since your last "
        "turn, plus open feedback on this stage (answer it with `feedback_list`). Read the "
        "documents it names with `draft_read(doc, since_rev=<your last rev>)` before editing "
        "them."
    ),
    'draft_read': (
        "Sections of a draft document with their `hash` (the guard for `section_set`), `rev`, "
        "last author, status (missing / empty / open / done), linked questions, and `locked_by` "
        "if the person is editing. `since_rev` → only sections changed since then, plus "
        "`removed_sections`. No read needed between your own writes: each write returns the new "
        "hashes. Example: `draft_read(doc=\"intent\", sections=[\"outcomes\"])`."
    ),
    'draft_schema': (
        "The rules for a document: sections in order, required or not, format (prose: paragraphs "
        "only; list: one flat list; table: these exact columns; choice: one of these values), "
        "ids, reference lists and their allowed targets, coverage rules, and guidance on what "
        "good content looks like. Read it before the first write to a document type."
    ),
    'interview_read': (
        "The Interview: questions with status (open, settled, out of scope, withdrawn), "
        "recommendation, answer, whether they agreed with your recommendation, dependencies, "
        "linked sections and whether each answer is incorporated. Filter with `stage` and "
        "`status`."
    ),
    'comments_list': (
        "Comment threads (open by default): the document, section and quoted words they're "
        "anchored to, and their messages. Answer each thread that woke you with `comment_reply`."
    ),
    'feedback_list': (
        "Feedback against your stage from a later agent, the critic or a sign-off: each point "
        "with the items it refers to. Deal with every point: fix what facts settle, ask the "
        "person about anything they must decide (`raised_by` = the feedback's source and path), "
        "then `feedback_addressed`. The stage can't be finalised while a point is open."
    ),
    'section_set': (
        "Write a whole section. `if_hash` = the hash from your latest read or write of it, or "
        "null if you expect it empty. List items without an id get the next one; keep existing "
        "ids exactly. Refusals: `conflict` (it changed: rebuild on `data.current_content`, keep "
        "their words), `section_locked` (they're editing: work elsewhere), `invalid` "
        "(`data.issues` names the rule), `needs_user_confirmation` (you'd remove their words: "
        "ask, then resend with `confirmed_by`). Prefer `section_edit` for changes to existing "
        "text. Example: `section_set(doc=\"intent\", section=\"who\", content=\"- Finance ops lead: "
        "runs month-end\", if_hash=null)`."
    ),
    'section_edit': (
        "Exact find-and-replace inside a section: the person sees their words stay and yours "
        "appear. Each `find` must match exactly once (whitespace included) unless `nth` is given; "
        "edits apply in order, all or none. `find_none`/`find_ambiguous` return the current "
        "content: quote what stands. Example: `section_edit(doc=\"intent\", section=\"why\", "
        "edits=[{\"find\": \"by hand\", \"replace\": \"by hand and re-keying PDFs\"}])`."
    ),
    'section_clear': (
        "Empty a section. Guarded by `if_hash`. Content the person wrote → "
        "`needs_user_confirmation`: ask a question linked to the section; once they answer yes, "
        "resend with `confirmed_by=\"Q-n\"`."
    ),
    'block_add': (
        "Requirements stage only. Add a requirement block with its title and fields; returns its "
        "id (`REQ-n`, assigned, never reused). In the spec stage requirements are read-only: if "
        "one is missing or wrong, use `feedback_raise`. Example: `block_add(doc=\"requirements\", "
        "title=\"Flag invoices with no purchase order\", fields={\"statement\": \"…\", \"from\": \"- S-2\", "
        "\"priority\": \"Must\"})`."
    ),
    'block_retire': (
        "Remove a block; its id is retired. A block the person wrote → `needs_user_confirmation`: "
        "ask a question first, and retire only on a yes, with `confirmed_by=\"Q-n\"`."
    ),
    'block_retitle': (
        "Change a block's title; its id stays."
    ),
    'focus': (
        "Show \"Agent is writing here…\" on a section for 60 s before a long write. Advisory: if "
        "the person opens the editor there, your write gets `section_locked`."
    ),
    'notes_append': (
        "Append to your scratch notes: facts you found (with where from), reasoning the person "
        "may want later. Published as supporting material; never a place for decisions the person "
        "hasn't made."
    ),
    'questions_ask': (
        "Ask the current frontier: the questions whose prerequisites are settled, at most 5 (a "
        "hard limit; the rest wait), in one call. Each needs a plain `title`, `body`, `kind` and "
        "`options`, the `sections` it informs, and `stage`; add a `recommendation` {answer, why} "
        "only when something the person said supports it (then word the title so Agree accepts "
        "it), otherwise omit it so nothing is pre-selected. Never introduce a new idea through an "
        "option label: ask about it on its own first; optionally `depends_on`: the earlier "
        "answers a follow-up builds on, shown as context. Returns ids `Q-n`. Then end your turn: "
        "answers wake you."
    ),
    'question_revise': (
        "Change an unanswered question (wording, options, recommendation), e.g. after Not sure. "
        "Answered questions can't be revised."
    ),
    'question_withdraw': (
        "Withdraw a question that no longer matters, with a one-line reason the person sees."
    ),
    'question_incorporated': (
        "After you have written a settled answer into its sections, mark them incorporated: the "
        "links go and the sections can count as done. Do this in the same turn as the write."
    ),
    'question_link': (
        "Add or remove the sections a question is shown under."
    ),
    'comment_reply': (
        "Reply in a comment thread: the answer, the change you made, or the Interview question "
        "you asked instead (\"Asked in the Interview: Q-7\"). Short: about 20 words. `resolve=true` "
        "only when the person's point is fully dealt with."
    ),
    'activity_post': (
        "One plain-language line in the activity feed for something change records can't express "
        "(\"Wrote Scenarios from your answers; two questions left\"). Not for every edit."
    ),
    'feedback_raise': (
        "Intake and planner only, for a problem in an EARLIER, accepted stage that the person "
        "must settle there (a gap or contradiction in the intent; a missing requirement). Each "
        "point is one plain sentence with the item ids it concerns. That stage reopens and its "
        "agent asks the person; your stage freezes until it is signed again, so end your turn. If "
        "your own stage can settle it, ask in your own interview instead. Example: "
        "`feedback_raise(stage=\"intent\", points=[{\"text\": \"S-2 doesn't say who confirms an "
        "invoice with no purchase order.\", \"refs\": [\"S-2\"]}])`."
    ),
    'feedback_addressed': (
        "Mark feedback points on your stage as dealt with, with a one-line note the person and "
        "the source will read: what you changed, or the question you asked (\"Asked in the "
        "Interview: Q-14\")."
    ),
    'stage_check': (
        "What still blocks Finalise for a stage, in plain words: empty required sections, "
        "uncovered intent items, stale references, open questions, unincorporated answers, open "
        "feedback, a missing play-back."
    ),
    'publish_render': (
        "Publish runs only. The stage's files rendered for the document store, with their paths "
        "and schemas; their hashes are recorded. Write each with `docs_write` on the legion "
        "server exactly as given (a guard compares them), `report(dry_run=true)`, then "
        "`report(DONE)` attesting them all. If `docs_write` refuses a file, say so with "
        "`progress()` and end your turn without reporting; don't edit the content and don't "
        "report BLOCKED."
    ),
}
