"""The M7 verdict over the finished sessions: a table per session and the Q63 threshold
(docs/drafting-workspace/15-agent-sessions.md), as markdown.

    .venv/bin/python scripts/drafting_sessions/report.py [--out .m7-runs]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from session import ROOT, content_trouble  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / ".m7-runs"))
    a = ap.parse_args()
    # a session's own directory (not backups like <name>.before-resume)
    runs = sorted(p for p in Path(a.out).iterdir() if (p / "report.json").exists() and "." not in p.name)
    rows, writes, fmt, streak, gave_up, artefacts = [], 0, 0, 0, [], []
    accepted = True
    for p in runs:
        r = json.loads((p / "report.json").read_text())
        j = json.loads((p / "judge.json").read_text()) if (p / "judge.json").exists() else {}
        s = j.get("scores", {})
        # measured again with the current definitions, from every call and published file
        t = content_trouble(json.loads((p / "calls.json").read_text()),
                            json.loads((p / "published.json").read_text()))
        writes += t["writes"]
        fmt += t["format_refusals"]
        streak = max(streak, t["longest_attempt_streak"])
        gave_up += [g | {"session": r["scenario"]} for g in t["gave_up"]]
        artefacts += [x | {"session": r["scenario"]} for x in t["artefacts"]]
        done = r["error"] is None and r["stages"].get("spec") in ("awaiting_signoff", "accepted")
        ok = done and s.get("no_assumptions", 0) >= 4 and s.get("facts_kept", 0) >= 4
        accepted &= ok
        rows.append(
            f"| {r['scenario']} | {'yes' if done else 'no: ' + str(r['error'])[:60]} | "
            f"{' / '.join(str(r['turns_per_stage'][k]) for k in ('intent', 'requirements', 'spec'))} | "
            f"{r['questions']} | {r['writes']} | {sum(r['refused'].values())} "
            f"({', '.join(f'{k} {v}' for k, v in r['refused'].items())}) | {r['retries']} | "
            f"{t['format_refusals']} | {s.get('no_assumptions', '–')} | {s.get('facts_kept', '–')} | "
            f"${r['agent_cost_usd']} | {r['minutes']} |")
    rate = fmt / writes if writes else 0.0
    crossed = {
        "1. escaping artefact in a published document": bool(artefacts),
        f"2. content-trouble refusals over 10 % of writes ({fmt}/{writes} = {rate:.1%})": rate > 0.10,
        f"3. more than 3 attempts in a row for one write (longest {streak})": streak > 3,
        f"4. a write given up ({len(gave_up)})": bool(gave_up),
    }
    print("| Session | Completed | Turns (intent / req / spec) | Questions | Writes | Refused | Retries | "
          "Content trouble | No assumptions | Facts kept | Agent cost | Minutes |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    print("\n".join(rows))
    print("\n**Threshold (15):**\n")
    for k, v in crossed.items():
        print(f"- {k}: {'**crossed**' if v else 'not crossed'}")
    for g in gave_up:
        print(f"  - gave up: {json.dumps(g)}")
    for p in runs:
        t = content_trouble(json.loads((p / "calls.json").read_text()),
                            json.loads((p / "published.json").read_text()))
        for g in t["gave_up_other"]:
            print(f"  - not counted (refused for what or where, not how): {p.name}: {json.dumps(g)}")
    for x in artefacts:
        print(f"  - artefact: {json.dumps(x, ensure_ascii=False)}")
    verdict = "crossed: add the CLI (Q63)" if any(crossed.values()) else "not crossed: MCP only (Q63)"
    print(f"\n**Q63:** {verdict}. **M7 accepted:** {'yes' if accepted and len(runs) >= 5 else 'no'}.")


if __name__ == "__main__":
    main()
