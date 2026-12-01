"""The draft store (docs/drafting-workspace 06, 07, 10): the one write path, guards, ids,
authorship, locks, completeness, comments, history and migration."""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from drafting_fixtures import INTENT, REG, REQS, ROOT, registry

from legion_orch.drafting import Actor, DraftError, DraftStore
from legion_orch.drafting.model import LOCK_TTL_S, section_hash
from legion_orch.store import SchemaRegistry

C = "c1"
AGENT = Actor.agent("explorer", "explore", turn_id="t1")
INTAKE = Actor.agent("intake", "intake")
USER = Actor.user("sam", "tab-1")
OTHER_TAB = Actor.user("sam", "tab-2")


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    confirmed = set()

    def make(reg=REG):
        conn = sqlite3.connect(tmp_path / "state.db", check_same_thread=False)
        return DraftStore(conn, threading.RLock(), reg, clock=clock,
                          confirm=lambda c, q, d, s: (q, d, s) in confirmed)
    s = make()
    s.create_workspace(C, "make invoices less painful")
    s.open_stage(C, "intent", "explore", "explore", titles={"intent": "Invoices"})
    return s, clock, confirmed, make


def err(fn, *a, **kw) -> DraftError:
    with pytest.raises(DraftError) as e:
        fn(*a, **kw)
    return e.value


def sections_of(md: str) -> dict[str, str]:
    """The intent example's sections, by key."""
    r = REG.get("intent").rules
    p = r.parse(md)
    strip = re.compile(r"^- \*\*[A-Z]+-[0-9]+\*\* ", re.M)
    return {k: strip.sub("- ", t.body) for k, t in r._texts(p).items() if t.body}


# ------------------------------------------------------------------------------- writes
def test_set_read_and_hash_guard(env):
    s, *_ = env
    out = s.section_set(AGENT, C, "intent", "summary", "Make it less painful.", None)
    h = out["hashes"]["summary"]
    assert out["ok"] and h == section_hash("Make it less painful.") and out["rev"] > 0
    got = s.read(C, "intent", ["summary"])["sections"][0]
    assert got["content"] == "Make it less painful." and got["last_actor"]["kind"] == "agent"
    e = err(s.section_set, AGENT, C, "intent", "summary", "Other.", None)
    assert e.code == "conflict" and e.data["current_hash"] == h
    assert e.data["current_content"] == "Make it less painful."
    s.section_set(AGENT, C, "intent", "summary", "Other.", h)


def test_invalid_writes_are_refused_with_issues(env):
    s, *_ = env
    e = err(s.section_set, AGENT, C, "intent", "summary", "- a list", None)
    assert e.code == "invalid" and e.data["issues"][0]["code"] == "format_mismatch"
    e = err(s.section_set, AGENT, C, "intent", "who", "- a\n  - nested", None)
    assert e.data["issues"][0]["code"] == "list_nested"
    assert err(s.section_set, AGENT, C, "intent", "nope", "x", None).code == "unknown_section"
    assert err(s.read, C, "nope").code == "unknown_doc"


def test_find_and_replace(env):
    s, *_ = env
    s.section_set(AGENT, C, "intent", "why", "Month-end takes five days. It takes long.", None)
    out = s.section_edit(AGENT, C, "intent", "why", [{"find": "five", "replace": "five working"}])
    assert s.read(C, "intent", ["why"])["sections"][0]["content"].startswith(
        "Month-end takes five working days.")
    e = err(s.section_edit, AGENT, C, "intent", "why", [{"find": "seven", "replace": "x"}])
    assert e.code == "find_none" and "five working" in e.data["current_content"]
    e = err(s.section_edit, AGENT, C, "intent", "why", [{"find": "takes", "replace": "needs"}])
    assert e.code == "find_ambiguous" and e.data["count"] == 2
    s.section_edit(AGENT, C, "intent", "why", [{"find": "takes", "replace": "needs", "nth": 2}])
    assert "It needs long." in s.read(C, "intent", ["why"])["sections"][0]["content"]
    # all or none
    before = s.read(C, "intent", ["why"])["sections"][0]["hash"]
    err(s.section_edit, AGENT, C, "intent", "why",
        [{"find": "Month-end", "replace": "Close"}, {"find": "absent", "replace": "x"}])
    assert s.read(C, "intent", ["why"])["sections"][0]["hash"] == before
    assert out["ok"]


# ---------------------------------------------------------------------------------- ids
def test_ids_assigned_kept_and_never_reused(env):
    s, *_ = env
    out = s.section_set(AGENT, C, "intent", "outcomes", "- First\n- Second", None)
    assert s.read(C, "intent", ["outcomes"])["sections"][0]["content"] == \
        "- **O-1** First\n- **O-2** Second"
    h = out["hashes"]["outcomes"]
    # O-2 removed: retired. A new item gets O-3, never O-2
    out = s.section_set(AGENT, C, "intent", "outcomes", "- **O-1** First\n- Third", h)
    assert s.read(C, "intent", ["outcomes"])["sections"][0]["content"] == \
        "- **O-1** First\n- **O-3** Third"
    h = out["hashes"]["outcomes"]
    assert err(s.section_set, AGENT, C, "intent", "outcomes", "- **O-2** Back", h).code == "id_retired"
    assert err(s.section_set, AGENT, C, "intent", "outcomes", "- **O-9** Made up", h).code == \
        "id_changed"


def test_blocks_add_retitle_retire(env):
    s, *_ = env
    s.open_stage(C, "requirements", "intake", "explore")
    s.set_stage(C, "intent", state="accepted")
    out = s.block_add(INTAKE, C, "requirements", "Match on arrival",
                      {"statement": "Invoices match.", "priority": "Must"})
    assert out["id"] == "REQ-1" and s.read(C, "requirements")["blocks"][0]["title"] == \
        "Match on arrival"
    s.block_retitle(INTAKE, C, "requirements", "REQ-1", "Match invoices on arrival")
    s.block_retire(INTAKE, C, "requirements", "REQ-1", "duplicate")
    assert s.block_add(INTAKE, C, "requirements", "Again")["id"] == "REQ-2"
    assert err(s.block_add, INTAKE, C, "requirements", "x", {"nope": "y"}).code == "unknown_section"
    assert err(s.block_retire, INTAKE, C, "requirements", "REQ-1", "x").code == "unknown_section"
    removed = s.read(C, "requirements", since_rev=0)["removed_sections"]
    assert "REQ-1.statement" in removed


# -------------------------------------------------------------------- who writes what
def test_removing_what_the_person_wrote_needs_their_yes(env):
    s, _, confirmed, _ = env
    s.lock_acquire(USER, C, "intent", "outcomes")
    out = s.section_set(USER, C, "intent", "outcomes", "- Theirs\n- Also theirs", None)
    s.lock_release(USER, C, "intent", "outcomes")
    h = out["hashes"]["outcomes"]
    # rewording is fine; removing their item isn't, without a settled yes
    e = err(s.section_set, AGENT, C, "intent", "outcomes", "- **O-1** Theirs", h)
    assert e.code == "needs_user_confirmation"
    e = err(s.section_set, AGENT, C, "intent", "outcomes", "- **O-1** Theirs", h,
            confirmed_by="Q-3")
    assert e.code == "needs_user_confirmation" and "Q-3" in e.message
    confirmed.add(("Q-3", "intent", "outcomes"))
    s.section_set(AGENT, C, "intent", "outcomes", "- **O-1** Theirs", h, confirmed_by="Q-3")
    # emptying a section they wrote
    out = s.section_set(USER, C, "intent", "why", "Their words.", None)
    e = err(s.section_clear, AGENT, C, "intent", "why", out["hashes"]["why"])
    assert e.code == "needs_user_confirmation"
    # the person removes their own content freely
    s.section_clear(USER, C, "intent", "why", out["hashes"]["why"])


def test_permissions(env):
    s, *_ = env
    assert err(s.notes_append, USER, C, "x").code == "agent_only"
    s.notes_append(AGENT, C, "- 1,800 invoices a month (Q-4)")
    s.notes_append(AGENT, C, "- second fact")
    assert s.read(C, "notes")["sections"][0]["content"].count("\n") == 2
    assert err(s.section_set, Actor.agent("x", "gone"), C, "intent", "why", "x", None).code == \
        "stale_ticket"
    s.open_stage(C, "requirements", "intake")
    assert err(s.section_set, INTAKE, C, "intent", "why", "x", None).code == "stage_readonly"
    assert err(s.section_set, USER, C, "risk", "content", "{}", None).code == "agent_only"
    for state, code in (("publishing", "stage_publishing"), ("frozen", "stage_frozen"),
                        ("accepted", "stage_readonly")):
        s.set_stage(C, "intent", state=state)
        assert err(s.section_set, AGENT, C, "intent", "why", "x", None).code == code
        assert err(s.section_set, USER, C, "intent", "why", "x", None).code == code


def test_agent_only_sections_and_json_documents(tmp_path):
    clock = Clock()
    s = DraftStore(sqlite3.connect(tmp_path / "s.db", check_same_thread=False), threading.RLock(),
                   REG, clock=clock)
    s.create_workspace(C)
    s.open_stage(C, "spec", "design")
    planner = Actor.agent("planner", "design")
    e = err(s.section_set, USER, C, "spec", "flow", "x", None)
    assert e.code == "agent_only"
    s.section_set(planner, C, "spec", "flow", "Data goes in.\n\n```py\nx = 1\n```", None)
    assert err(s.section_set, planner, C, "oracle", "content", "{not json", None).code == "invalid"
    assert err(s.section_set, planner, C, "oracle", "content", '{"a": 1}', None).code == "invalid"
    assert err(s.section_set, planner, C, "oracle", "outcomes", "{}", None).code == "unknown_section"
    out = s.section_set(planner, C, "tickets", "content", '{"b":1,"a":[1]}', None)
    assert s.read(C, "tickets")["sections"][0]["content"] == '{\n  "b": 1,\n  "a": [\n    1\n  ]\n}'
    assert out["progress"] == {"tickets": 1.0}


def test_interview_is_question_tools_only(env):
    s, *_ = env
    tx_doc = {"doc": "interview", "stage": None, "kind": "json"}
    assert err(s._check_write, AGENT, C, tx_doc, "Q-1").code == "use_question_tools"


# ------------------------------------------------------------------------------- locks
def test_locks_block_the_agent_and_other_tabs(env):
    s, clock, *_ = env
    lk = s.lock_acquire(USER, C, "intent", "why")
    assert lk["holder"]["id"] == "sam"
    e = err(s.section_set, AGENT, C, "intent", "why", "x", None)
    assert e.code == "section_locked" and "expires_at" in e.data
    e = err(s.lock_acquire, OTHER_TAB, C, "intent", "why")
    assert e.code == "section_locked" and e.data["same_user"] is True
    assert err(s.section_set, OTHER_TAB, C, "intent", "why", "x", None).code == "section_locked"
    assert err(s.lock_release, OTHER_TAB, C, "intent", "why").code == "section_locked"
    s.section_set(USER, C, "intent", "why", "Mine.", None)        # the holder writes
    # renewal keeps it; expiry 2 minutes after the last renewal frees it
    clock.t += LOCK_TTL_S - 1
    s.lock_acquire(USER, C, "intent", "why")
    clock.t += LOCK_TTL_S - 1
    assert err(s.section_edit, AGENT, C, "intent", "why",
               [{"find": "Mine", "replace": "Ours"}]).code == "section_locked"
    clock.t += 2
    s.section_edit(AGENT, C, "intent", "why", [{"find": "Mine", "replace": "Ours"}])
    s.lock_acquire(USER, C, "intent", "why")
    s.lock_release(USER, C, "intent", "why")
    s.section_edit(AGENT, C, "intent", "why", [{"find": "Ours", "replace": "Mine"}])
    assert err(s.lock_acquire, AGENT, C, "intent", "why").code == "invalid"


def test_focus(env):
    s, *_ = env
    assert "until" in s.focus(AGENT, C, "intent", "who")
    assert s.overview(C)["focus"]["section"] == "who"


def test_restart_keeps_drafts_and_drops_locks(env):
    s, _, _, make = env
    s.section_set(AGENT, C, "intent", "summary", "Kept.", None)
    s.lock_acquire(USER, C, "intent", "why")
    s2 = make()
    assert s2.read(C, "intent", ["summary"])["sections"][0]["content"] == "Kept."
    s2.section_set(AGENT, C, "intent", "why", "No lock now.", None)


def test_concurrent_writes_are_serialised(env):
    s, *_ = env
    s.section_set(AGENT, C, "intent", "why", "start", None)

    def append(i):
        try:
            return s.section_edit(AGENT, C, "intent", "why", [{"find": "start", "replace": f"start{i}"}])
        except DraftError as e:
            return e.code
    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(append, range(16)))
    content = s.read(C, "intent", ["why"])["sections"][0]["content"]
    oks = [r for r in results if isinstance(r, dict)]
    assert len(oks) == 16 and content.startswith("start") and len(content) > 20
    revs = [c["rev"] for c in s.history(C)]
    assert revs == sorted(set(revs), reverse=True)        # one record per rev, no gaps lost


# --------------------------------------------------------------- completeness & progress
def test_status_progress_and_stage_check(env):
    s, *_ = env
    ov = s.overview(C)
    assert ov["stages"][0]["state"] == "drafting" and ov["documents"][0]["progress"] == 0.0
    check = s.stage_check(C, "intent")
    assert not check["complete"] and any(i["code"] == "required_empty" for i in check["issues"])
    for k, v in sections_of(INTENT).items():
        s.section_set(AGENT, C, "intent", k, v, None)
    st = s.read(C, "intent")
    assert {x["key"]: x["status"] for x in st["sections"]}["terms"] == "empty"
    assert st["progress"] == 1.0
    assert s.stage_check(C, "intent") == {"valid": True, "complete": True, "issues": []}
    # an open question linked to a section keeps it open
    s.links = lambda c, d, k: ["Q-4"] if k == "why" else []
    assert {x["key"]: x["status"] for x in s.read(C, "intent")["sections"]}["why"] == "open"
    assert s.stage_check(C, "intent")["issues"][0]["code"] == "open_question"


def test_requirements_coverage_against_the_intent(env):
    s, *_ = env
    for k, v in sections_of(INTENT).items():
        s.section_set(AGENT, C, "intent", k, v, None)
    s.open_stage(C, "requirements", "intake")
    s.set_stage(C, "intent", state="accepted")
    r = REG.get("requirements").rules
    p = r.parse(REQS)
    for b in p.blocks:
        s.block_add(INTAKE, C, "requirements", b.title,
                    {f: t.body for f, t in b.fields.items()})
    assert s.read(C, "requirements")["progress"] == 1.0
    assert s.render(C, "requirements").split("\n", 1)[1] == REQS.split("\n", 1)[1]
    e = err(s.section_set, INTAKE, C, "requirements", "REQ-1.from", "- S-9", s.read(
        C, "requirements", ["REQ-1.from"])["sections"][0]["hash"])
    assert e.data["issues"][0]["code"] == "ref_unresolved"


# ------------------------------------------------------------------- comments, history
def test_comments(env):
    s, *_ = env
    out = s.comment_start(USER, C, "intent", "why", "What does reconciliation mean?",
                          quote="reconciliation")
    th = out["thread"]["thread"]
    assert err(s.comment_start, AGENT, C, "intent", "why", "x").code == "user_only"
    s.comment_reply(AGENT, C, th, "Matching invoices to orders.", resolve=True)
    assert s.comments_list(C) == []
    assert s.comments_list(C, "resolved")[0]["messages"][1]["actor"]["kind"] == "agent"
    s.comment_resolve(USER, C, th, reopen=True)
    assert len(s.comments_list(C)) == 1
    assert err(s.comment_reply, USER, C, "c-99", "x").code == "unknown_thread"
    assert err(s.comment_start, USER, C, "intent", "why", " ").code == "invalid"


def test_history_records_every_change(env):
    s, *_ = env
    s.section_set(AGENT, C, "intent", "why", "One.", None)
    s.section_edit(AGENT, C, "intent", "why", [{"find": "One", "replace": "Two"}])
    h = s.history(C, doc="intent", section="why")
    assert [c["kind"] for c in h] == ["section_edited", "section_set"]
    assert h[0]["before"] == "One." and h[0]["after"] == "Two." and h[0]["actor"]["turn_id"] == "t1"
    assert h[0]["edits"] == [{"before": "One", "after": "Two"}]
    assert s.history(C, turn="t1", limit=1)[0]["kind"] == "section_edited"


def test_mode_is_the_persons(env):
    s, *_ = env
    assert s.set_mode(USER, C, "intent", "draft_first")["mode"] == "draft_first"
    assert err(s.set_mode, AGENT, C, "intent", "explore").code == "user_only"
    assert err(s.set_mode, USER, C, "intent", "chaos").code == "invalid"


# ---------------------------------------------------------------------------- migration
def test_schema_change_migrates_at_stage_open(env, tmp_path):
    s, clock, _, make = env
    s.section_set(AGENT, C, "intent", "summary", "Kept.", None)
    s.section_set(AGENT, C, "intent", "constraints", "- Must use the ledger", None)
    # writes are validated against the pinned version, whatever the registry says now
    d = tmp_path / "schemas"
    shutil.copytree(ROOT / "assets" / "schemas", d)
    for f in (ROOT / "docs/drafting-workspace/examples/schemas").glob("*.json"):
        shutil.copy(f, d)
    body = json.loads((d / "intent.json").read_text())
    body["sections"] = [x for x in body["sections"] if x["key"] != "constraints"]
    body["sections"].append({"key": "budget", "heading": "Budget", "required": True,
                             "format": "prose"})
    (d / "intent.json").write_text(json.dumps(body))
    s2 = make(SchemaRegistry(d))
    s2.section_set(AGENT, C, "intent", "constraints", "- Still the old schema", s2.read(
        C, "intent", ["constraints"])["sections"][0]["hash"])
    s2.set_stage(C, "intent", state="accepted")
    s2.open_stage(C, "intent", "explore.2")               # a Reopen: migrate
    keys = [x["key"] for x in s2.read(C, "intent")["sections"]]
    assert "budget" in keys and "constraints" not in keys
    assert "Still the old schema" in s2.read(C, "notes")["sections"][0]["content"]
    assert s2.history(C, doc="intent")[0]["kind"] == "schema_migrated"
    assert err(s2.section_set, AGENT, C, "intent", "why", "x", None).code == "stale_ticket"
    s2.section_set(Actor.agent("explorer", "explore.2"), C, "intent", "budget", "£5k.", None)


def test_registry_fixture_is_fresh():
    assert registry().get("intent").rules is not None


def test_delta_spec_drafts_follow_the_requirements(env):
    s, *_ = env
    s.open_stage(C, "spec", "design")
    planner = Actor.agent("planner", "design")
    out = s.sync_delta_specs(C, [("REQ-1", "Match on arrival"), ("REQ-2", "Ask the budget holder")])
    assert out["created"] == ["specs/REQ-1", "specs/REQ-2"]
    assert s.read(C, "specs/REQ-1")["title"] == "REQ-1 — Match on arrival"
    s.section_set(planner, C, "specs/REQ-2", "change", "Kept through a retirement.", None)
    out = s.sync_delta_specs(C, [("REQ-1", "Match on arrival")])
    assert out["removed"] == ["specs/REQ-2"]
    assert err(s.read, C, "specs/REQ-2").code == "unknown_doc"
    assert "specs/REQ-2" not in [d["doc"] for d in s.overview(C)["documents"]]
    out = s.sync_delta_specs(C, [("REQ-1", "x"), ("REQ-2", "y"), ("REQ-3", "z")])
    assert out == {"created": ["specs/REQ-3"], "removed": [], "restored": ["specs/REQ-2"]}
    assert s.read(C, "specs/REQ-2", ["change"])["sections"][0]["content"] == \
        "Kept through a retirement."
    assert s.sync_delta_specs(C, [("REQ-1", "x"), ("REQ-2", "y"), ("REQ-3", "z")]) == {
        "created": [], "removed": [], "restored": []}
