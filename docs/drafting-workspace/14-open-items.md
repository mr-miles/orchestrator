# 14 — Open items

Every product decision in the design tree is settled (00). These are the remaining items: facts
to confirm against Legion's code while building, and later-version work. None of them changes the
design.

## Confirm against Legion while building

1. **Provider profile paths.** Check that the `legion-mcp` provider profile and gateway inspection
   (`protocol: mcp`) cover a second path, `/drafting/mcp`, on the same listener (03 § 3). If they
   don't, add a `legion-drafting` profile using the same template vocabulary.
2. **Attempt accounting.** Find where a run that ends without an accepted report is counted
   against the attempt limit (`services/agent_runs.py`), and exempt drafting turns (03 § 4).
3. **Resumed turn with MCP.** `sandboxes/turn.py` deliberately runs consult/reflection turns
   without MCP. The drafting turn needs a variant that keeps the payload's `mcp.json` and tools.
4. **`signer: requester`.** Sign-off criteria are signed by `decision_owners`. Add a per-criterion
   signer and record who the change's requester is (`control/change.json` has no such field
   today).
5. **`selection.json` shape.** Write the intent's `sources` completeness rule (every selected
   finding cited) against the real `selection` schema.
6. **`spec.md` sections.** The proposed sections (05) need confirming against the `plan-format`
   skill, which today defines the spec overview's content.
7. **Stale rules.** Confirm that `stale:` in the workflow file can express "reopened intent ⇒
   intake and design redo".
8. **Markdown round-trip.** The rich editor's serialiser must produce exactly the canonical
   markdown the validator expects. Settle this with golden tests per section format (12).

## Later versions

- Research sub-agents with read-only web access and a Research document (Q41).
- A CLI with file input for the agent, if the scripted sessions call for it (Q63).
- More than one human per workspace, and per-viewer presence (Q6).
- A graph view of the intent → requirements → delta specs chain.
