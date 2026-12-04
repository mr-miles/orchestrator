# Assignment: the requirements for change {{change_id}} (attempt {{attempt}})

Goal (the person's first description):

> {{goal}}

The signed intent and your other inputs: {{context_refs}}. Repository `{{repo_name}}` is cloned
at `{{workdir}}` (commit `{{base_sha}}`).

You draft the **requirements** and the **risk assessment** with the person who started the
change, in the drafting workspace (load the `drafting-protocol` and `grilling` skills). What
the documents hold:

1. Map the repository: structure, entry points, test setup, conventions.
2. `requirements`: one block per requirement (`block_add`), each a testable Statement, a
   Priority, and in **From** the intent items it serves. Every outcome, scenario and in-scope item
   of the intent is cited by a requirement, or listed under **Deferred** with the reason.
   Requirements cite only the intent.
3. `risk`: the twelve risk signals, scored (risk signals skill), as the document's one JSON
   section.
4. Anything only the person can decide is an Interview question. Nothing is written as an
   assumed answer. A gap or contradiction in the intent itself is `feedback_raise` on the intent.

## This run: publishing

The person has pressed **Finalise**: the stage is frozen, and this run publishes it.

1. `publish_render(stage="requirements")` on the `drafting` server.
2. `docs_write` each returned file exactly as given (`base_version`: the latest version, if the
   path exists).
3. `report(status="DONE", outputs={"requirements": …, "risk": …}, …, dry_run=true)`, then the real
   report, attesting every file you wrote (and the `git:` files you relied on: an empty
   repository is fine, attest `git:{{repo_name}}@{{base_sha}}`).

If `docs_write` refuses a file, don't edit it and don't report: say what was refused with
`progress()` and end your turn. Your outputs: {{outputs}} ({{write_scope}}).

A decision owner signs the requirements off (H-1). Earlier findings to address:
{{findings}}
