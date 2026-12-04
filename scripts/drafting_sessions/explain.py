"""Look inside a finished session (M7): the change's timeline and its runs, or one run's agent
log as tool calls and results.

    .venv/bin/python scripts/drafting_sessions/explain.py .m7-runs/<scenario> [--events N]
    .venv/bin/python scripts/drafting_sessions/explain.py .m7-runs/<scenario> --run r0012 [--events N]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from legion_orch.config import load_config  # noqa: E402
from legion_orch.workflow.engine import Controller  # noqa: E402


def timeline(ce, n: int) -> None:
    for e in ce.timeline_events()[-n:]:
        msg = (e.get("message") or "").replace("\n", " | ")
        if msg.startswith("file:") and msg.endswith("written"):
            continue
        print(e.get("at", "")[11:19], e.get("kind"), e.get("ticket"), msg[:400])
    print("--- runs")
    for r in ce.runs.values():
        print(r.id, r.role, r.ticket, "drafting" if r.drafting else "", r.status,
              r.failure.reason[:300] if r.failure else "")


def run_log(ce, run: str, n: int) -> None:
    out = []
    for line in (ce.stored_log(run) or "").splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        for c in (ev.get("message") or {}).get("content") or []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "tool_use":
                out.append(f"{ev.get('legion_ts', '')} USE {c['name']} {json.dumps(c.get('input'))[:300]}")
            elif c.get("type") == "tool_result":
                r = c.get("content")
                r = r if isinstance(r, str) else json.dumps(r)
                out.append(f"   RES {'ERR ' if c.get('is_error') else ''}{r[:300]}")
            elif c.get("type") == "text" and ev.get("type") == "assistant":
                out.append(f"   TXT {c['text'][:400]}")
        if ev.get("type") == "result":
            out.append("RESULT " + json.dumps({k: ev.get(k) for k in (
                "subtype", "num_turns", "total_cost_usd", "result")})[:500])
    print("\n".join(out[-n:]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("session")
    ap.add_argument("--run")
    ap.add_argument("--events", type=int, default=60)
    a = ap.parse_args()
    d = Path(a.session).resolve()
    os.chdir(d)
    ctl = Controller(load_config(d / "orchestrator.yaml"))
    ctl.load()
    ce = next(iter(ctl.changes.values()))
    run_log(ce, a.run, a.events) if a.run else timeline(ce, a.events)


if __name__ == "__main__":
    main()
