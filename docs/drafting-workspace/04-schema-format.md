# 04 — Schema format (extended markdown rule files)

There is **one schema per document type**. It is used by every writer — the agent, the user's
editors, and Legion's document store — so nobody can put an invalid document anywhere, drafts
included (decision log Q62, QR2). Schemas are Legion's existing rule files in
`assets/schemas/<name>.json`, bound to paths by `assets/schemas/bindings.yaml`. This document
defines the **extensions** to the `x-format: markdown` rule format. Existing rule files
(`required_headings`, `required_patterns`) keep working unchanged.

Structured markdown, not JSON, is the format for human-authored documents because it is easier
to read and review (QI1). JSON stays for documents only machines edit (`risk.json`, `oracle.json`,
`interview.json`).

## Two levels: valid and complete

Every rule in a schema belongs to one of two levels (QR2c):

| Level | Checked | Meaning |
|-------|---------|---------|
| **valid** | on **every write** — drafts and the document store | Structure, formats, ids, and references that resolve in the sections being written. An invalid write is refused. |
| **complete** | on **publish**, and again by the document store on the published path | Every required section filled, coverage rules hold, no open-question links. An incomplete draft is fine (it drives the progress bar); an incomplete document cannot be published. |

The document store checks **valid + complete** for every path bound to a schema with any
complete-level rule: a required section, `min_items`, `min_rows`, `repeat.min`, or a
`completeness` rule. Every schema with `sections` or `repeat` has some, so published documents
are always finished. The drafting component checks **valid** on every write and reports
**completeness** as status.

**A write is validated for the sections it writes.** Structure and formats are checked for the
whole document, but references (`item_ref`, `note_ids`) only in the sections being written. A
reference elsewhere that has gone dangling, because its target was deleted, retired or changed
in a reopened earlier stage, is a complete-level `ref_stale` issue on its own section. That way a
user who deletes AC-2 isn't refused because *Scenarios checked* still cites it; the citing
section shows "AC-2 no longer exists: pick again" instead. A publish checks every reference.

The controller is the **only** validator (Q62). Browser editors read the same rule file to
restrict input (which formats, which columns, which ids may be referenced) but never decide
validity themselves.

## Top-level keys

```jsonc
{
  "x-format": "markdown",
  "description": "…",                 // shown to agents (docs_schema) and as a tooltip
  "title": {"required": true},          // the document starts with one '# <title>' line
  "sections": [ SectionRule, … ],       // ordered; see below
  "repeat": RepeatRule,                 // optional: a repeating section (e.g. one per requirement)
  "completeness": [ CoverageRule, … ],  // optional: cross-document completeness rules
  // legacy keys, still honoured (both are 'valid' level):
  "required_headings": ["…"],
  "required_patterns": ["…"], "pattern_descriptions": ["…"]
}
```

A document with `sections` is **closed**: only the declared `## ` headings may appear, in the
declared order (with `repeat`, see § RepeatRule for where blocks go). Optional sections that are
empty are omitted.

## SectionRule

```jsonc
{
  "key": "outcomes",                  // stable key, used by tools, links, item_ref
  "heading": "Outcomes",              // the exact '## ' heading text
  "required": true,                   // complete-level: must be non-empty
  "format": "prose" | "list" | "table" | "choice" | "technical",
  "author": "any" | "agent",          // "agent": the user can comment but not edit (default "any")
  "after_repeat": false,              // with `repeat`: true places this section after the blocks
  "guidance": "What is different when it's done, in the user's words.",  // agent + empty-state hint

  // list only
  "item_id": "O",                     // items carry ids O-1, O-2 … (see Item ids)
  "item_ref": {"doc": "intent", "sections": ["outcomes", "scenarios"]},  // items ARE references
  "min_items": 1, "max_items": 20,    // min_items is complete-level; max_items is valid-level

  // table only
  "columns": [{"name": "Term", "required": true}, {"name": "Meaning", "required": true}],
  "min_rows": 1,                      // complete-level

  // choice only
  "enum": ["Must", "Should", "Could"]
}
```

### Formats (all valid-level)

| Format | Allowed content |
|--------|-----------------|
| `prose` | Paragraphs with inline **bold**, *italic*, inline code, URLs and `[[wiki links]]`. No headings, lists, tables, images, HTML or code blocks. |
| `list` | Exactly one bullet list. Each item is a single paragraph of prose-level inline markdown. No nesting. |
| `table` | Exactly one GFM table whose header row equals `columns` (names, order). Cells are plain inline text, no line breaks. Required columns must be non-empty in every row (QI5). |
| `choice` | A single line equal to one of `enum`. |
| `technical` | Markdown for technical detail: paragraphs, lists, GFM tables, fenced code blocks (with a language tag), and `###`–`######` headings. No `#`/`##` headings, no HTML, no images. Used for contracts, data and control flow, and similar. Always `"author": "agent"`: there is no user editor for it (Q8), only comments. |

Every format: max 20 000 characters per section; Unicode NFC; `\r\n` normalised to `\n`.

### Item ids (`item_id`)

For lists that later documents point at (QI3, QI6):

- Every item starts with its id in bold: `- **O-2** Month-end closes in three days.`
- Ids are `<prefix>-<n>`, unique in the document, and **never reused**: once `O-3` is deleted it
  is retired. The drafting component records retired ids per document. The one exception is
  undoing the deletion itself, which restores the item with its original id (10).
- Writers never choose ids. An item written **without** an id is given the next free one; an
  item **with** an id must keep it (changing or inventing an id is refused, `id_changed`).
- The editor shows ids as read-only chips.

### Typed references (`item_ref`)

References between documents exist **only** as list items in a section declaring `item_ref`
(QR2b). Prose may mention ids or use `[[wiki links]]`, but those are navigation only and are
never checked.

- Each item is an id, optionally followed by ` — <note>`: `- S-2` or `- S-4 — deferred to phase 2`.
- Valid-level, in the sections being written: every id must exist (not retired) in one of the
  named `sections` of the referenced `doc` **of the same change**, as the resolver sees it (§
  Implementation notes). Elsewhere a dangling id is `ref_stale` (complete-level).
- `doc` names a document type of the change: `intent`, `requirements`, `selection`.
- For a **JSON** document, which has no sections, use `"ids"` instead of `"sections"`: a path to the
  id strings, in a small JSONPath subset (`$.a.b`, `[*]`). For example
  `{"doc": "selection", "ids": "$.selected[*].id"}` gives the selected findings `F-n`.
- `"note": "required"` makes the note mandatory (e.g. the reason for a deferred item).
- `"note_ids": "<key>"` makes the note a comma-separated list of item ids from section `<key>` of
  **this** document, checked at the valid level. For example, `- S-1 — AC-1, AC-2` in a delta
  spec says which acceptance criteria check scenario S-1.
- The editor offers a **picker** of eligible items (id + text); free typing is not possible.
- In published files ids stay bare. Readers (UI, agents) resolve them to the item text.

## RepeatRule — repeating sections

For documents made of a variable number of like blocks, e.g. one block per requirement (QR1).

```jsonc
"repeat": {
  "id": "REQ",                                   // blocks are '## REQ-<n> — <title>'
  "min": 1,                                      // complete-level
  "fields": [                                    // each field is a '### <label>' sub-section
    {"key": "statement", "label": "Statement", "required": true, "format": "prose"},
    {"key": "from", "label": "From", "required": true, "format": "list",
     "item_ref": {"doc": "intent", "sections": ["outcomes", "scenarios", "in_scope"]}},
    {"key": "priority", "label": "Priority", "required": true, "format": "choice",
     "enum": ["Must", "Should", "Could"]},
    {"key": "notes", "label": "Notes", "required": false, "format": "prose"}
  ]
}
```

- Block ids follow the item-id rules (assigned, unique, never reused). `REQ-n` matches Legion's
  existing `REQ-<n>` pattern, so the old check still passes.
- Fields use every SectionRule key except `heading` (they use `label`).
- `sections` and `repeat` may be combined. Fixed sections come first, then the repeated blocks,
  then fixed sections marked `"after_repeat": true` (the requirements' **Deferred**).
- Each block field is a **section** for locking, editing, comments and history (06): its section
  key is `REQ-4.statement`.

## CoverageRule — completeness across documents

```jsonc
"completeness": [
  {"rule": "covers",
   "targets": {"doc": "intent", "sections": ["outcomes", "scenarios", "in_scope"]},
   "by": ["repeat.from", "deferred"],
   "message": "Every outcome, scenario and in-scope item needs a requirement or a reason it is deferred."}
]
```

Optional `"when": "doc_exists"`: the rule applies only if the target document exists in the
change. For example, the intent's Sources rule applies only to design-review changes, which have a
`selection`.

`covers`: every live item id in `targets` must be referenced by at least one `item_ref` list named
in `by` (`repeat.<field>` = that field in any block; a plain key = a fixed section). Always
complete-level. `targets` takes `sections` for markdown documents or `ids` for JSON ones, as `item_ref`
does. The message is shown to the user in plain words and to the agent.

`has_doc`: every live block of a repeat in another document has a document of its own, and that
document is complete. Used by the spec overview, so the spec stage needs one finished delta spec
per live requirement:

```jsonc
{"rule": "has_doc",
 "for_each": {"doc": "requirements", "repeat": "REQ"},
 "doc": "specs/{id}",
 "message": "Every requirement needs a finished delta spec."}
```

## Open-question links

Links from a section to Interview questions are **metadata**, not content (08). The validator
treats a section as incomplete while it is linked to a question that is open, or settled but not
yet incorporated (Q29, Q31). No schema key is needed.

## Error and status shapes

Validation returns issues, never free text only:

```json
{"level": "invalid", "section": "outcomes", "code": "list_nested",
 "message": "Items can't contain sub-lists.", "line": 3}
{"level": "incomplete", "section": "scenarios", "code": "required_empty",
 "message": "Scenarios hasn't been written yet."}
```

`message` is plain language suitable for a non-technical user (they never see `code`). Codes:
`title_missing`, `unknown_section`, `section_order`, `heading_level`, `format_mismatch`,
`list_nested`, `table_columns`, `table_cell_empty`, `choice_value`, `too_large`, `max_items`,
`id_missing`, `id_changed`, `id_duplicate`, `id_retired`, `ref_unresolved`, `ref_not_allowed`,
`required_empty`, `min_items`, `min_rows`, `repeat_min`, `coverage`, `has_doc`, `ref_stale`,
`schema_changed` (06 § Schema versions), `open_question`, `agent_only` (a user write to an
`"author": "agent"` section). Stage-level issues from `stage_check` add `playback_missing` and
`feedback_open` (06).

## Implementation notes

- Parse with a CommonMark + GFM parser (`markdown-it-py` with the table plugin) into a block tree;
  check the tree, never regexes over raw text (the legacy keys aside).
- `SchemaRegistry.validate()` gains a `level` argument and the set of sections being written;
  `check()` (Legion's guard G-W3) uses `valid+complete` for published paths, with every section.
- Cross-document rules (`item_ref`, `covers`, `has_doc`) need a resolver:
  `resolve(change_id, doc_type)` → item ids by section. Two implementations:
  - **The store's resolver reads the signed pointers**: the versions recorded in the root
    ticket's `pointers` when a sign-off approved them. Not the latest version: a publish that
    failed, or was rejected, leaves unsigned versions in the store, and nothing may be checked
    against those.
  - **The drafting resolver** reads the current stage's drafts, and the signed versions for
    earlier stages (which are read-only while the current stage drafts, 06). Documents of the
    stage being published resolve against each other in the store's check too: a requirements
    publish checks its own `REQ-n` ids and the signed intent. Within one publish run, documents of
    the stage resolve against the versions that run has already written, so `publish_render`
    lists files in dependency order (delta specs before `spec.md`).
