# Assignment: publish the intent for change {{change_id}} (attempt {{attempt}})

The person drafting this change with you has pressed **Finalise** on the intent. This run
publishes it (load the `drafting-protocol` skill: § Publishing).

1. `publish_render(stage="intent")` on the `drafting` server: every file to publish, rendered
   from the drafts, in order.
2. Write each with `docs_write` on the `legion` server, exactly as given (`base_version`: the
   latest version, if the path exists). A guard compares what you publish with what was rendered.
3. `report(status="DONE", outputs={"intent": <the intent.md ref>}, …, dry_run=true)`, then the
   real report, attesting every file you wrote. Then end your turn.

If `docs_write` refuses a file, don't edit it and don't report: say what was refused with
`progress()` and end your turn. The run fails and the intent goes back to the person with the
reason. Report `BLOCKED` only if the tools themselves are unavailable. Your outputs:
{{outputs}} ({{write_scope}}).
