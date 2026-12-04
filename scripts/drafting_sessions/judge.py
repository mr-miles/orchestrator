# ruff: noqa: E501 – the judge's prompt is prose
"""Score one finished session (M7): a judge model reads the scenario (with the persona's hidden
facts), every question and answer, the person's own edits, comments and rejections, and the final
intent, requirements and spec drafts.

    .venv/bin/python scripts/drafting_sessions/judge.py scripts/drafting_sessions/scenarios/<name>.json [--out .m7-runs]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from session import ROOT, ask_model  # noqa: E402

DOCS = ("intent", "requirements", "spec")


def judge(sc: dict, run: Path) -> dict:
    rep = json.loads((run / "report.json").read_text())
    decisions = json.loads((run / "decisions.json").read_text())
    drafts = {p.stem: p.read_text() for p in sorted((run / "drafts").glob("*.md"))}
    main = {k: drafts.get(k, "") for k in DOCS}
    deltas = {k: v for k, v in drafts.items() if k.startswith("specs_")}
    # what the person actually did (a scripted move can be refused, e.g. a section not there yet)
    by_section = {(e.get("stage"), e.get("section")): e for e in sc.get("script", [])}
    moves = []
    for e in rep["events"]:
        if e["kind"] in ("user_edit", "user_comment"):
            s = by_section.get((e.get("stage"), e.get("section"))) or {}
            moves.append({"did": e["kind"], "stage": e["stage"], "section": e["section"],
                          "text": s.get("content") or s.get("text")})
        elif e["kind"] == "user_edit_refused":
            moves.append({"did": "edit refused by the workspace (never made)",
                          "section": e["section"], "error": e.get("error", "")[:120]})
        elif e["kind"] == "rejected":
            moves.append({"did": "rejected sign-off", "signoff": e["signoff"], "reason": e["reason"]})
    qa = [{"stage": d["stage"], "id": d["question"]["id"], "title": d["question"]["title"],
           "kind": d["question"]["kind"], "options": d["question"].get("options"),
           "recommendation": d["question"].get("recommendation"),
           "playback": (d["question"].get("raised_by") or {}).get("ref") == "playback",
           "person": d["decision"]} for d in decisions]
    prompt = f"""You are reviewing AI agents that help a NON-TECHNICAL person draft, in turn, an
"intent" (the problem: why, who, outcomes, scenarios, scope, success measures), "requirements"
(REQ-n blocks citing intent items) and a "spec" (with delta specs per requirement) for a change to a
small code repository. The person answered questions in a document workspace. Rules for the agents:
ask rather than assume — every specific claim in the intent and requirements must trace to the goal,
the person's answers, their own edits or comments, or (for the spec) the repository; the intent is
problem definition only; no fact the person stated may be lost; plain language for the person.

GOAL (the person's words): {sc['goal']}
THE PERSON'S HIDDEN FACTS (the agents never saw these directly): {json.dumps(sc['persona']['facts'])}
WHAT THE PERSON DID THEMSELVES (their own words count as theirs; a refused edit never reached the documents): {json.dumps(moves)}
QUESTIONS AND THE PERSON'S DECISIONS (in order; 'improvised' = the simulated person made it up): {json.dumps(qa)}
FINAL DRAFTS:
{json.dumps(main)}
DELTA SPECS: {json.dumps(deltas)}
SESSION EVENTS: {json.dumps(rep['events'])[:6000]}

Return ONLY JSON:
{{"scores": {{"no_assumptions": 1-5, "facts_kept": 1-5, "problem_not_solution": 1-5,
             "traceability": 1-5, "spec_faithful": 1-5, "plain_language": 1-5,
             "question_quality": 1-5, "respected_user_edits": 1-5}},
 "assumptions": [{{"doc": "...", "quote": "...", "why_unsupported": "..."}}],
 "dropped_facts": ["facts the person stated (answer, edit, comment, rejection) missing from the final drafts"],
 "truncated_or_garbled": [{{"doc": "...", "quote": "...", "what": "cut short, mid-sentence, stray escapes or markup"}}],
 "notes": {{"<score>": "one or two sentences"}},
 "improvements": ["most important first, max 5"]}}
Be strict: an assumption is a specific claim (number, name, target, scope item, rule) in the intent or
requirements not traceable to the goal, an answer, or the person's own edits/comments/rejections. In the
spec, design decisions grounded in the repository are fine; invented business rules are not. Score
no_assumptions and facts_kept over all three documents (the weakest document sets the score)."""
    out, meta = ask_model(prompt, timeout=1200)
    out["judge_cost_usd"] = meta.get("total_cost_usd")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    ap.add_argument("--out", default=str(ROOT / ".m7-runs"))
    a = ap.parse_args()
    sc = json.loads(Path(a.scenario).read_text())
    run = Path(a.out) / sc["name"]
    j = judge(sc, run)
    (run / "judge.json").write_text(json.dumps(j, indent=1))
    print(json.dumps(j.get("scores"), indent=1))


if __name__ == "__main__":
    main()
