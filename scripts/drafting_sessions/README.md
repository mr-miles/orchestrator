# Scripted drafting sessions (M7)

The real controller and the real drafting agents, with a fake user played by a model from a
persona (`scenarios/*.json`). See `docs/drafting-workspace/15-agent-sessions.md` for what is
measured and the Q63 threshold. Runs on demand, never in CI: each session takes one to two hours
and costs real model usage.

```sh
# one session (the local runner: the agents run on this machine, without isolation)
.venv/bin/python scripts/drafting_sessions/session.py scripts/drafting_sessions/scenarios/invoice.json
# score it
.venv/bin/python scripts/drafting_sessions/judge.py scripts/drafting_sessions/scenarios/invoice.json
# the verdict over every finished session
.venv/bin/python scripts/drafting_sessions/report.py
```

Results go to `.m7-runs/<scenario>/` (`report.json`, `judge.json`, `calls.json` – every drafting
tool call with its result, `decisions.json` – the fake user's, `drafts/`, `published.json`) and
into the change's `control/digests/session.json`, beside Legion's per-run digests.

A scenario: `goal`, `mode`, `requester`, `persona` (`who`, `style`, `facts`, `unknowns`), `repo`
(files of the small repository the change is on) and `script`, the person's own moves:

- `{"stage", "action": "edit_during_turn", "turn", "doc", "section", "content", "delay_s", "hold_s"}`
- `{"stage", "action": "comment", "after_round", "doc", "section", "text"}`
- `{"stage", "action": "reject", "signoff": "H-0" | "H-1" | "H-E1", "reason"}` (once)
