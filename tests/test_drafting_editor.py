"""Editor values ↔ canonical markdown (docs/drafting-workspace 09 § Editors, 12): the server is
the one serialiser, and what the editor sends always comes back the same."""
from __future__ import annotations

import sqlite3
import threading
import unicodedata

import httpx
import pytest
from drafting_fixtures import INTENT, REG, REQS
from engine_harness import Flow, scenario
from hypothesis import given, settings
from hypothesis import strategies as st

from legion_orch.drafting import DraftError
from legion_orch.drafting import editor as ed
from legion_orch.server.web import build_app
from legion_orch.store.mdrules import Part, _check_format, _Text

INTENT_RULES = REG.get("intent").rules
REQ_RULES = REG.get("requirements").rules
PROSE = INTENT_RULES.part("why")
LIST = INTENT_RULES.part("who")
IDS = INTENT_RULES.part("outcomes")
TABLE = INTENT_RULES.part("terms")
REFS = REQ_RULES.part("REQ-1.from")
CHOICE = REQ_RULES.part("REQ-1.priority")


def valid(part: Part, body: str) -> bool:
    issues: list = []
    return _check_format(_Text(part.key, part, body, 0), issues) is not None and not issues


def value_of(part: Part, body: str):
    items = INTENT_RULES.section_items(part.key, body) if part is LIST or part is IDS else (
        REQ_RULES.section_items(part.key, body) if part is REFS else None)
    return ed.to_editor(part, body, items)


def text(t: str, *marks: str, href: str | None = None) -> dict:
    ms = [{"type": m} for m in marks] + ([{"type": "link", "attrs": {"href": href}}] if href else [])
    return {"type": "text", "text": t} | ({"marks": ed._marks_of(ms)} if ms else {})


# ------------------------------------------------------------------------- examples
def test_the_worked_examples_load_and_save_unchanged_where_canonical():
    for rules, doc in ((INTENT_RULES, INTENT), (REQ_RULES, REQS)):
        for key, t in rules._texts(rules.parse(doc)).items():
            part = rules.part(key)
            if not t.body or not ed.editable(part):
                continue
            items = rules.section_items(key, t.body) if part.fmt == "list" else None
            v = ed.to_editor(part, t.body, items)
            back = ed.from_editor(part, v)
            assert valid(part, back), (key, back)
            # prose is re-flowed onto one line per paragraph; everything else is as written
            if part.fmt == "prose":
                assert back == "\n\n".join(" ".join(p.split()) for p in t.body.split("\n\n"))
            else:
                assert back == t.body.strip("\n"), key
            assert ed.to_editor(part, back, rules.section_items(key, back) if items is not None
                                else None) == v


def test_marks_links_and_escapes():
    doc = {"type": "doc", "content": [{"type": "paragraph", "content": [
        text("Close "), text("faster", "bold"), text(" and "), text("safer ", "bold", "italic"),
        text("with "), text("pay_run()", "code"), text(" see "),
        text("the guide", href="https://example.com/a b"), text(" — 5 * 3 [x] <b> &amp;")]}]}
    md = ed.from_editor(PROSE, doc)
    assert md == ("Close **faster** and ***safer*** with `pay_run()` see "
                  "[the guide](<https://example.com/a b>) — 5 \\* 3 \\[x\\] \\<b\\> \\&amp;")
    assert valid(PROSE, md)
    assert ed.to_editor(PROSE, md) == doc | {"content": [{"type": "paragraph", "content": [
        text("Close "), text("faster", "bold"), text(" and "), text("safer", "bold", "italic"),
        text(" with "), text("pay_run()", "code"), text(" see "),
        text("the guide", href="https://example.com/a%20b"), text(" — 5 * 3 [x] <b> &amp;")]}]}


def test_line_starts_that_would_become_structure_are_escaped():
    for start in ("# Not a heading", "- not a list", "+ nor this", "1. nor this", "1) or this"):
        md = ed.from_editor(PROSE, {"type": "doc", "content": [
            {"type": "paragraph", "content": [text(start)]}]})
        assert valid(PROSE, md), md
        assert ed.to_editor(PROSE, md)["content"][0]["content"][0]["text"] == start


def test_lists_keep_ids_and_new_items_have_none():
    v = {"items": [{"id": "O-1", "content": [text("Faster close")]},
                   {"id": None, "content": [text("Fewer "), text("manual", "italic"), text(" steps")]},
                   {"id": None, "content": []}]}
    md = ed.from_editor(IDS, v)
    assert md == "- **O-1** Faster close\n- Fewer *manual* steps"
    with pytest.raises(DraftError) as e:
        ed.from_editor(IDS, {"items": [{"id": "X-1", "content": [text("x")]}]})
    assert e.value.code == "invalid"
    assert ed.from_editor(REFS, {"items": [{"ref": "O-1", "note": None},
                                           {"ref": "S-2", "note": "the  late case"}]}) == \
        "- O-1\n- S-2 — the late case"
    with pytest.raises(DraftError):
        ed.from_editor(REFS, {"items": [{"ref": "free text", "note": None}]})


def test_tables_choices_and_what_has_no_editor():
    md = ed.from_editor(TABLE, {"rows": [[[text("PO")], [text("Purchase order | form")]],
                                         [[], []]]})
    assert md == "| Term | Meaning |\n| --- | --- |\n| PO | Purchase order \\| form |"
    assert valid(TABLE, md)
    assert value_of(TABLE, md) == {"rows": [[[text("PO")], [text("Purchase order | form")]]]}
    with pytest.raises(DraftError):
        ed.from_editor(TABLE, {"rows": [[[text("one cell")]]]})
    assert ed.from_editor(CHOICE, {"value": "Must"}) == "Must"
    with pytest.raises(DraftError):
        ed.from_editor(CHOICE, {"value": "Maybe"})
    spec = REG.get("spec").rules
    with pytest.raises(DraftError) as e:
        ed.from_editor(spec.part("contracts"), {"type": "doc", "content": []})
    assert e.value.code == "not_editable"
    with pytest.raises(DraftError):          # what the schema can't hold isn't accepted
        ed.from_editor(PROSE, {"type": "doc", "content": [{"type": "heading", "content": []}]})
    with pytest.raises(DraftError):
        ed.from_editor(PROSE, {"type": "doc", "content": [{"type": "paragraph", "content": [
            {"type": "image", "attrs": {"src": "x"}}]}]})
    with pytest.raises(DraftError):
        ed.from_editor(PROSE, {"type": "doc", "content": [{"type": "paragraph", "content": [
            text("x", href="javascript:alert(1)")]}]})


# ------------------------------------------------------------------- property tests
CHARS = st.text(st.characters(codec="utf-8", exclude_categories=("Cs", "Cc", "Zl", "Zp")),
                min_size=1, max_size=12)
MARKSETS = st.sampled_from([(), ("bold",), ("italic",), ("bold", "italic"), ("code",),
                            ("link",), ("link", "bold")])


@st.composite
def inline(draw, min_size=1):
    nodes = []
    for _ in range(draw(st.integers(min_size, 5))):
        t, marks = draw(CHARS), draw(MARKSETS)
        if "code" in marks:
            t = t.replace("`", "'")
        nodes.append(text(t, *[m for m in marks if m != "link"],
                          href="https://example.com/x" if "link" in marks else None))
    return nodes


def canonical(nodes: list[dict]) -> list[dict]:
    """What survives a trip by design: whitespace is outside marks, adjacent runs merge,
    blank runs drop, spaces at the ends of a paragraph go (markdown trims them)."""
    md = ed.inline_to_md(nodes)
    return ed.inline_from_md(md)


@settings(max_examples=300, deadline=None)
@given(st.lists(inline(), min_size=1, max_size=3))
def test_prose_values_survive_a_save(paras):
    doc = {"type": "doc", "content": [{"type": "paragraph", "content": p} for p in paras]}
    md = ed.from_editor(PROSE, doc)
    if not md:
        return
    assert valid(PROSE, md), md
    again = ed.to_editor(PROSE, md)
    assert ed.from_editor(PROSE, again) == md          # serialising is stable
    plain = [" ".join(unicodedata.normalize("NFC", "".join(n["text"] for n in p)).split())
             for p in paras]
    got = [" ".join("".join(n["text"] for n in p.get("content", [])).split())
           for p in again["content"]]
    assert got == [p for p in plain if p]              # the words are exactly what was typed


@settings(max_examples=200, deadline=None)
@given(st.lists(inline(), min_size=1, max_size=4))
def test_list_values_survive_a_save(items):
    v = {"items": [{"id": None, "content": c} for c in items]}
    md = ed.from_editor(LIST, v)
    if not md:
        return
    assert valid(LIST, md), md
    again = value_of(LIST, md)
    assert ed.from_editor(LIST, again) == md
    assert len(again["items"]) == len(md.split("\n"))


@settings(max_examples=200, deadline=None)
@given(st.lists(st.tuples(inline(), inline()), min_size=1, max_size=3))
def test_table_values_survive_a_save(rows):
    md = ed.from_editor(TABLE, {"rows": [[a, b] for a, b in rows]})
    assert valid(TABLE, md), md
    assert ed.from_editor(TABLE, value_of(TABLE, md)) == md


# -------------------------------------------------------------------------- the API
@scenario(intent=False)
async def test_editor_endpoint_and_saving_an_editor_value(f: Flow):
    base = f"/api/changes/{f.ce.cid}/drafts/docs/intent/sections"
    who = {"approver": "sam", "client_id": "tab-1"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=build_app(f.ctl)),
                                 base_url="http://op") as c:
        got = (await c.get(f"{base}/outcomes/editor")).json()
        assert got["rule"]["format"] == "list" and got["rule"]["item_id"] == "O"
        h = got["hash"] or None
        r = await c.put(f"{base}/outcomes", json=who | {"if_hash": h, "editor": {"items": [
            {"id": None, "content": [text("Month-end in "), text("two", "bold"), text(" days")]}]}})
        assert r.status_code == 200, r.text
        got = (await c.get(f"{base}/outcomes/editor")).json()
        assert got["value"]["items"][0]["id"] == "O-1"
        assert got["value"]["items"][0]["content"][1] == text("two", "bold")
        # an unchanged value writes nothing
        before = (await c.get(f"/api/changes/{f.ce.cid}/drafts")).json()["rev"]
        r = await c.put(f"{base}/outcomes", json=who | {"if_hash": got["hash"],
                                                        "editor": got["value"]})
        assert r.status_code == 200
        assert (await c.get(f"/api/changes/{f.ce.cid}/drafts")).json()["rev"] == before
        r = await c.put(f"{base}/summary", json=who | {"if_hash": None, "editor": {
            "type": "doc", "content": [{"type": "bulletList"}]}})
        assert r.status_code == 400 and r.json()["error"]["message"]


def test_store_round_trip_for_agent_written_prose(tmp_path):
    from legion_orch.drafting import Actor, DraftStore
    s = DraftStore(sqlite3.connect(tmp_path / "s.db", check_same_thread=False), threading.RLock(), REG)
    s.create_workspace("c1")
    s.open_stage("c1", "intent", "explore")
    agent = Actor.agent("explorer", "explore")
    s.section_set(agent, "c1", "intent", "why", "Wrapped\nline with a_b and *it*.", None)
    body = s.read("c1", "intent", ["why"])["sections"][0]["content"]
    v = ed.to_editor(PROSE, body)
    assert ed.from_editor(PROSE, v) == "Wrapped line with a\\_b and *it*."
