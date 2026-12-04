# Assignment: plan change {{change_id}} (tier {{tier}}, attempt {{attempt}})

Goal: {{goal}}

Signed-off inputs (read all of them first): {{context_refs}}

Repository at `{{workdir}}`, commit `{{base_sha}}`.

You draft the spec with the person who started the change, in the drafting workspace (load the
`drafting-protocol` and `grilling` skills). The documents, following the plan format skill and
the workflow skill (`legion-workflow`: the skeleton your tickets go into and what tier {{tier}}
requires):

* `spec` – the overview (Overview, Contracts, File placement, Data and control flow,
  Compatibility, Failure modes), and one delta spec `specs/<REQ-id>` per live requirement
  (created for you): Current behaviour, Change, Contracts, Acceptance criteria and the intent
  scenarios they check. The requirements are read-only to you: a missing or wrong one is
  `feedback_raise` on the requirements;
* `oracle.json` – the acceptance tests, commands, criteria (and at R2+ verification surfaces);
* `environment.json` – the sandboxes (sandbox environment skill);
* `tickets.json` – your plan as tickets: the builds `into: builds` (inside `delivery`), each with the criteria the
  tier requires (the integration is `delivery`'s own criterion, already there); and your
  decision about the skeleton's `scaffold` – its work, or cancelled.

Every build must be decision-complete: its `verification` commands must be able to exit 0 using
only its own `files_modified`, against the repository's real configuration and the oracle's
tests (check compiler/type-checker includes that pull in other builds' or protected files, and
per-file coverage thresholds that apply to files the build may not touch). Never leave an
instruction like "adjust until it passes".

`oracle`, `environment` and `tickets` are JSON documents of one section each; the person
comments on them, you change them.

How it is built is yours, grounded in the repository: files, functions, formats, libraries.
**What it does to people is theirs**, even in the spec. That covers who gets what and when, what
happens to someone the normal path doesn't fit (no contact details, a foreign number), what is
kept and for how long, limits, and where it runs (operating system, machine). Ask before writing
any of these: a question with your recommendation, linked to the section. An edge case you
found in the repository is a question for them, not a rule you choose. Every condition
the person attached to an answer in any stage (a go-live gate, "tell me if…") is in the spec:
as an acceptance criterion, a failure mode or a compatibility note.

## This run: publishing

The person has pressed **Finalise**: the stage is frozen, and this run publishes it.
`publish_render(stage="spec")` on the `drafting` server, `docs_write` each returned file exactly
as given (`base_version`: the latest version, if the path exists), then report `DONE` with
`outputs: {"spec", "specs": [...], "oracle", "environment", "tickets"}`, attesting every file you
wrote and the `git:` files your design depends on. Check with `report(..., dry_run=true)` first:
it runs every plan guard and the tier policy. If `docs_write` refuses a file, don't edit it and
don't report: say what was refused with `progress()` and end your turn.

Sandbox environment: {{environment}}

{{scaffold}}

Your outputs: {{outputs}}, in your ticket's directory ({{write_scope}}).

The critic judges your plan, then a decision owner signs it off (H-E1). What to address from the
last attempt (the critique's findings, or the decision owner's reasons):
{{findings}}
