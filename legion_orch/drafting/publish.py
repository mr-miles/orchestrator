"""Rendering a stage for the document store (docs/drafting-workspace/06 § Publishing).

``publish_render`` is called by the stage's agent during its publish run. It renders every file
the stage publishes, under ``tickets/<ticket>/``, in the order to write them (documents others
resolve against come first: delta specs before ``spec.md``), and records each file's sha256 on
the stage. The publish-render guard (03 § 5) later checks that what the agent attested is
exactly what was rendered.
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping

from .history import History
from .interview import Interview, render_decisions_md, render_interview_json, render_questions_md
from .model import CONTENT, INTERVIEW, NOTES, Actor, DraftError
from .store import DraftStore, _Tx

EXT = {"markdown": "md", "json": "json"}


def sha256(content: str) -> str:
    return "sha256:" + hashlib.sha256(content.encode()).hexdigest()


def _order(doc: str) -> tuple[int, str]:
    """Delta specs before the overview that requires them (``has_doc``)."""
    return (0 if doc.startswith("specs/") else 1, doc)


def render_stage(store: DraftStore, interview: Interview | None, change: str, stage: str) -> list[dict]:
    """Every file of the stage: ``[{path, content, schema}]``, paths relative to the change."""
    st = store._stage(change, stage)
    base = f"tickets/{st['ticket_id']}"
    files = []
    docs = sorted((d for d in store._docs(change) if d["stage"] == stage), key=lambda d: _order(d["doc"]))
    for rec in docs:
        content = store.render(change, rec["doc"], rec=rec)
        ext = "md" if rec["kind"] == "markdown" else "json"
        files.append({"path": f"{base}/{rec['doc']}.{ext}", "content": content, "schema": rec["schema"]})
    qs = interview.questions(change) if interview is not None else {}
    mine = [q for q in qs.values() if q["stage"] == stage]
    files.append({"path": f"{base}/questions.md", "content": render_questions_md(mine),
                  "schema": "questions"})
    sup = f"{base}/supporting"
    if interview is not None:
        files.append({"path": f"{sup}/interview.json", "schema": "interview",
                      "content": render_interview_json(change, stage, qs)})
    files.append({"path": f"{sup}/decisions.md", "schema": "markdown",
                  "content": render_decisions_md(stage, mine)})
    files.append({"path": f"{sup}/comments.md", "schema": "markdown",
                  "content": render_comments_md(store, change, stage)})
    notes = store._sections(change, NOTES).get(CONTENT)
    files.append({"path": f"{sup}/notes.md", "schema": "markdown",
                  "content": "# Notes\n\n" + (notes["content"] + "\n" if notes else "No notes.\n")})
    files.append({"path": f"{sup}/activity.md", "schema": "markdown",
                  "content": render_activity_md(store, change, stage, interview)})
    return files


def publish_render(store: DraftStore, interview: Interview | None, change: str, stage: str) -> dict:
    """The publish run's files, with their hashes recorded on the stage."""
    with store.lock:
        st = store._stage(change, stage)
        if st["state"] != "publishing":
            raise DraftError("not_publishing", f"The {stage} stage isn't being published.")
        files = render_stage(store, interview, change, stage)
        tx = _Tx(store, change, Actor("system", "drafting"))
        tx.stages[stage] = st | {"render": {f["path"]: sha256(f["content"]) for f in files}}
        tx.record("stage_rendered", None, detail={"stage": stage, "files": [f["path"] for f in files]})
        store._commit(tx)
        return {"ok": True, "files": files}


def render_comments_md(store: DraftStore, change: str, stage: str) -> str:
    docs = {d["doc"] for d in store._docs(change) if d["stage"] == stage} | {INTERVIEW}
    threads = [t for t in store.comments_list(change, None) if t["doc"] in docs]
    lines = [f"# Comments — {stage}", ""]
    for t in threads:
        where = f"{t['doc']} › {t['section']}" + (f" (“{t['quote']}”)" if t.get("quote") else "")
        lines += [f"## {t['thread']} — {where} — {t['status']}", ""]
        for m in t["messages"]:
            who = "Agent" if m["actor"]["kind"] == "agent" else m["actor"]["id"]
            lines.append(f"- {m['at']} · {who}: {' '.join(m['text'].split())}")
        lines.append("")
    if not threads:
        lines.append("No comments.")
    return "\n".join(lines).rstrip("\n") + "\n"


def render_activity_md(store: DraftStore, change: str, stage: str,
                       interview: Interview | None = None) -> str:
    """Plain-language activity on the stage since its previous publish (10, Q61)."""
    return History(store, interview).activity_md(change, stage)


def check_render(render: Mapping[str, str] | None, attested: Mapping[str, str]) -> list[str]:
    """The publish-render guard (03 § 5): every rendered file attested, each with its rendered
    hash. ``attested``: path → sha256 of the version the agent attested."""
    if not render:
        return ["publish_render wasn't called in this publish run"]
    out = []
    for path, h in render.items():
        if path not in attested:
            out.append(f"{path} was rendered but not attested")
        elif attested[path] != h:
            out.append(f"{path} differs from the draft that was finalised")
    return out
