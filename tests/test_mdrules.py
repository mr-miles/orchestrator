"""Structured markdown rule files (docs/drafting-workspace/04): formats, ids, references,
repeats, valid vs complete, coverage, and the signed-pointer resolver."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from drafting_fixtures import ASSETS, INTENT, REG, REQ1, REQS  # noqa: E402

from legion_orch.store import DocStore, MapResolver, Resolved, SchemaError, SchemaRegistry, SignedResolver
from legion_orch.store.mdrules import (
    COMPLETE,
    VALID,
    LayeredResolver,
    MarkdownRules,
    RuleError,
    json_ids,
    resolved_from,
)


def rules(name: str) -> MarkdownRules:
    return REG.get(name).rules


def as_resolved(name: str, content: str, resolver=None) -> Resolved:
    s = REG.get(name)
    return resolved_from(content, s.fmt, s.rules, resolver)


def intent_resolver(intent: str = INTENT, **more) -> MapResolver:
    return MapResolver({"intent": as_resolved("intent", intent), **more})


def codes(issues) -> list[str]:
    return [i.code for i in issues]


# a small schema exercising every format
TOY = {
    "x-format": "markdown", "title": {"required": True},
    "sections": [
        {"key": "summary", "heading": "Summary", "required": True, "format": "prose"},
        {"key": "items", "heading": "Items", "required": True, "format": "list", "item_id": "O",
         "min_items": 2, "max_items": 3},
        {"key": "terms", "heading": "Terms", "required": False, "format": "table", "min_rows": 2,
         "columns": [{"name": "Term", "required": True}, {"name": "Meaning", "required": True}]},
        {"key": "level", "heading": "Level", "required": True, "format": "choice",
         "enum": ["High", "Low"]},
        {"key": "tech", "heading": "Tech", "required": False, "format": "technical",
         "author": "agent"},
        {"key": "checked", "heading": "Checked", "required": False, "format": "list",
         "item_ref": {"doc": "intent", "sections": ["scenarios"], "note_ids": "items"}},
    ],
}
TOYR = MarkdownRules("toy", TOY)
GOOD = """# Toy

## Summary

Plain words with **bold**, *italic*, `code` and [a link](https://x.test) and [[wiki]].

## Items

- **O-1** First
- **O-2** Second

## Terms

| Term | Meaning |
| --- | --- |
| A | a |
| B | b |

## Level

High

## Tech

### Shape

```ts
type X = 1;
```

| a | b |
| - | - |
| 1 | 2 |

## Checked

- S-1 — O-1, O-2
"""


def toy(text: str, level=COMPLETE, **kw):
    kw.setdefault("resolver", intent_resolver())
    return TOYR.validate(text, level=level, **kw)


# ------------------------------------------------------------------------------- examples
def test_examples_are_valid_and_complete():
    r = intent_resolver()
    assert rules("intent").validate(INTENT, resolver=r) == []
    assert rules("requirements").validate(REQS, resolver=r) == []
    assert rules("delta-spec").validate(REQ1, resolver=r) == []
    assert TOYR.validate(GOOD, resolver=r) == []


def test_example_items_and_blocks():
    i = rules("intent").items(INTENT)
    assert i.sections["outcomes"] == ["O-1", "O-2"]
    assert i.sections["scenarios"] == ["S-1", "S-2", "S-3"]
    assert rules("requirements").items(REQS).blocks == ["REQ-1", "REQ-2", "REQ-3"]


@pytest.mark.parametrize("schema,doc,find,replace,code", [
    ("intent", INTENT, "## Why\n", "## Reasons\n", "unknown_section"),
    ("intent", INTENT, "- **O-2**", "- **O-1**", "id_duplicate"),
    ("intent", INTENT, "- **S-3** ", "- ", "id_missing"),
    ("intent", INTENT, "## Summary\n\n", "## Summary\n\n- a list\n\n", "format_mismatch"),
    ("intent", INTENT, "# Fewer unmatched invoices at month-end\n", "", "title_missing"),
    ("requirements", REQS, "### Priority\n\nShould", "### Priority\n\nMaybe", "choice_value"),
    ("requirements", REQS, "- S-3\n", "- S-9\n", "ref_unresolved"),
    ("requirements", REQS, "- S-3\n", "- M-1\n", "ref_not_allowed"),
    ("requirements", REQS, "- S-3\n", "", "coverage"),
    ("requirements", REQS, "## REQ-2 — ", "## REQ-1 — ", "id_duplicate"),
    ("delta-spec", REQ1, "```ts", "```", "format_mismatch"),
    ("delta-spec", REQ1, "- S-1 — AC-1, AC-2", "- S-1 — AC-1, AC-7", "ref_unresolved"),
])
def test_mutated_examples_fail_with_the_expected_code(schema, doc, find, replace, code):
    assert find in doc
    issues = rules(schema).validate(doc.replace(find, replace, 1), resolver=intent_resolver())
    assert code in codes(issues), issues


# ------------------------------------------------------------------------------ every code
@pytest.mark.parametrize("find,replace,code", [
    ("## Summary", "## Summery", "unknown_section"),
    ("## Level\n\nHigh\n", "", "required_empty"),
    ("## Items", "## Level\n\nLow\n\n## Items", "section_order"),
    ("Plain words", "### Heading\n\nPlain words", "heading_level"),
    ("Plain words", "# Second title\n\nPlain words", "heading_level"),
    ("Plain words", "<b>x</b> Plain words", "format_mismatch"),
    ("Plain words", "![pic](p.png) Plain words", "format_mismatch"),
    ("- **O-2** Second", "- **O-2** Second\n  - nested", "list_nested"),
    ("- **O-1** First\n- **O-2** Second", "1. **O-1** First\n2. **O-2** Second", "format_mismatch"),
    ("| Term | Meaning |", "| Term | Means |", "table_columns"),
    ("| B | b |", "| B |  |", "table_cell_empty"),
    ("\nHigh\n", "\nMedium\n", "choice_value"),
    ("- **O-2** Second", "- Second", "id_missing"),
    ("- **O-2** Second", "- **O-1** Second", "id_duplicate"),
    ("- **O-2** Second", "- **O-2** Second\n- **O-3** Third\n- **O-4** Fourth", "max_items"),
    ("- **O-2** Second\n", "", "min_items"),
    ("| B | b |\n", "", "min_rows"),
    ("- S-1 — O-1, O-2", "- S-7 — O-1", "ref_unresolved"),
    ("- S-1 — O-1, O-2", "- O-1", "ref_not_allowed"),
    ("- S-1 — O-1, O-2", "- S-1 — O-1, O-9", "ref_unresolved"),
    ("- S-1 — O-1, O-2", "- S-1 — some words", "format_mismatch"),
    ("```ts", "```", "format_mismatch"),
    ("```ts\ntype X = 1;\n```", "    indented code", "format_mismatch"),
    ("# Toy\n", "# Toy\n\nloose text\n", "unknown_section"),
])
def test_issue_codes(find, replace, code):
    assert find in GOOD
    got = toy(GOOD.replace(find, replace, 1))
    assert code in codes(got), got
    assert all(i.message and "_" not in i.message.split()[0] for i in got)


def test_too_large():
    assert "too_large" in codes(toy(GOOD.replace("Plain words", "word " * 4100)))


def test_id_retired():
    assert codes(toy(GOOD, retired={"O-2"})) == ["id_retired"]
    blocks = rules("requirements").validate(REQS, resolver=intent_resolver(), retired={"REQ-3"})
    assert codes(blocks) == ["id_retired"]


def test_repeat_min_and_block_fields():
    r = rules("requirements")
    empty = "# Requirements\n"
    assert "repeat_min" in codes(r.validate(empty, resolver=intent_resolver()))
    no_prio = REQS.replace("### Priority\n\nShould\n", "")
    got = r.validate(no_prio, resolver=intent_resolver())
    assert [(i.code, i.section) for i in got] == [("required_empty", "REQ-3.priority")]
    assert r.validate(no_prio, level=VALID, resolver=intent_resolver()) == []
    bad = REQS.replace("### Notes", "### Comments")
    assert "unknown_section" in codes(r.validate(bad, resolver=intent_resolver()))
    swapped = REQS.replace("### Statement\n\nWhen an invoice is recorded",
                           "### Priority\n\nMust\n\n### Statement\n\nWhen an invoice is recorded")
    assert "section_order" in codes(r.validate(swapped, resolver=intent_resolver()))
    malformed = REQS.replace("## REQ-3 — Show", "## REQ-3: Show")
    assert "format_mismatch" in codes(r.validate(malformed, resolver=intent_resolver()))


def test_deferred_goes_after_the_blocks_and_needs_a_note():
    r = rules("requirements")
    after = REQS + "\n## Deferred\n\n- S-3 — phase 2\n"
    assert r.validate(after, resolver=intent_resolver()) == []
    before = REQS.replace("## REQ-1", "## Deferred\n\n- S-3 — phase 2\n\n## REQ-1", 1)
    assert "section_order" in codes(r.validate(before, resolver=intent_resolver()))
    no_note = REQS + "\n## Deferred\n\n- S-3\n"
    assert "format_mismatch" in codes(r.validate(no_note, resolver=intent_resolver()))
    # a deferred item covers what no requirement cites
    covered = REQS.replace("- S-3\n", "") + "\n## Deferred\n\n- S-3 — phase 2\n"
    assert r.validate(covered, resolver=intent_resolver()) == []


def test_valid_level_ignores_completeness():
    half = "# Toy\n\n## Items\n\n- **O-1** First\n"
    assert toy(half, level=VALID) == []
    assert set(codes(toy(half))) == {"required_empty", "min_items"}
    # an empty optional section has no minimum to meet
    assert "min_rows" not in codes(toy(half))


def test_code_fences_hide_headings():
    tech = GOOD.replace("type X = 1;", "## not a heading\n# nor this")
    assert toy(tech) == []


# ----------------------------------------------------------------------- written sections
def test_deleting_a_cited_item_leaves_ref_stale():
    """Deleting AC-2 isn't refused because Scenarios checked cites it (04, M3)."""
    r, dr = rules("delta-spec"), intent_resolver()
    cut = REQ1.replace(REQ1[REQ1.index("- **AC-2**"):REQ1.index("## Scenarios checked")], "\n")
    assert r.validate(cut, level=VALID, sections={"acceptance"}, resolver=dr) == []
    got = r.validate(cut, sections={"acceptance"}, resolver=dr)
    assert [(i.level, i.code, i.section) for i in got] == [
        ("incomplete", "ref_stale", "scenarios_checked")]
    # writing the citing section itself is refused while it cites a missing id
    assert codes(r.validate(cut, level=VALID, sections={"scenarios_checked"}, resolver=dr)) == [
        "ref_unresolved"]
    # the store checks every reference
    assert "ref_unresolved" in codes(r.validate(cut, resolver=dr))


def test_a_reopened_intent_makes_old_citations_stale_not_invalid():
    smaller = INTENT.replace(INTENT[INTENT.index("- **S-2**"):INTENT.index("- **S-3**")], "")
    r = rules("requirements")
    dr = intent_resolver(smaller)
    assert r.validate(REQS, level=VALID, sections={"REQ-1.statement"}, resolver=dr) == []
    got = r.validate(REQS, sections={"REQ-1.statement"}, resolver=dr)
    assert ("ref_stale", "REQ-2.from") in [(i.code, i.section) for i in got]


# ---------------------------------------------------------------------------- completeness
def test_sources_rule_applies_only_with_a_selection():
    r = rules("intent")
    sel = Resolved(data={"selected": [{"id": "F-1"}, {"id": "F-2"}]})
    dr = MapResolver({"selection": sel})
    assert "coverage" in codes(r.validate(INTENT, resolver=dr))
    with_sources = INTENT + "\n## Sources\n\n- F-1\n- F-2\n"
    assert r.validate(with_sources, resolver=dr) == []
    assert "ref_unresolved" in codes(r.validate(INTENT + "\n## Sources\n\n- F-3\n", resolver=dr))
    assert r.validate(INTENT, resolver=MapResolver({})) == []


def test_has_doc_needs_a_finished_delta_spec_per_requirement():
    spec = """# Spec

## Overview

Match invoices as they arrive.

## File placement

- app/invoices.py

## Data and control flow

Invoices flow from intake to matching.

## Compatibility

Nothing existing changes.

## Failure modes

- The match lookup fails: the invoice stays unmatched.
"""
    r = rules("spec")
    reqs = as_resolved("requirements", REQS, intent_resolver())
    done = as_resolved("delta-spec", REQ1, intent_resolver())
    half = as_resolved("delta-spec", REQ1.replace("## Change", "## Change\n\n").split(
        "## Contracts")[0], intent_resolver())
    assert not half.complete
    dr = MapResolver({"requirements": reqs, "specs/REQ-1": done, "specs/REQ-2": done,
                      "specs/REQ-3": half})
    got = r.validate(spec, resolver=dr)
    assert codes(got) == ["has_doc"] and "REQ-3" in got[0].message
    dr.docs["specs/REQ-3"] = done
    assert r.validate(spec, resolver=dr) == []


# ------------------------------------------------------------------------------ resolvers
def test_signed_resolver_reads_only_signed_versions(tmp_path):
    import sqlite3
    import threading
    store = DocStore(sqlite3.connect(tmp_path / "s.db", check_same_thread=False),
                     threading.RLock(), REG)
    base = "changes/c1/tickets/explore"
    none = MapResolver({})                              # no selection: Sources doesn't apply
    store.write(f"{base}/intent.md", INTENT, author="a", role="explorer", resolver=none)
    v2 = INTENT.replace("- **S-3**", "- **S-4**")       # a later, unsigned publish
    store.write(f"{base}/intent.md", v2, author="a", role="explorer", base_version=1,
                resolver=none)

    def schema_of(path):        # by document type: intent.md isn't bound until M4
        s = REG.get(Path(path).stem)
        return s.fmt, s.rules
    signed = SignedResolver({"intent": f"file:{base}/intent.md@1"},
                            lambda p, v: store.read(p, v).content, schema_of)
    assert signed.document("intent").sections["scenarios"] == ["S-1", "S-2", "S-3"]
    assert signed.document("requirements") is None
    assert rules("requirements").validate(REQS, resolver=signed) == []


def test_a_runs_own_document_resolves_its_references_through_every_layer(tmp_path):
    """A publish run's new delta spec cites the signed intent: checked for completeness inside
    the layered resolver, its references must reach the signed layer (found in M7: every delta
    spec looked unfinished, and the spec's publish was refused)."""
    import sqlite3
    import threading
    store = DocStore(sqlite3.connect(tmp_path / "s.db", check_same_thread=False),
                     threading.RLock(), REG)
    store.write("c/intent.md", INTENT, author="a", role="explorer", resolver=MapResolver({}))
    store.write("c/specs/REQ-1.md", REQ1, author="p", role="planner", resolver=intent_resolver())

    def schema_of(path):
        s = REG.get("delta-spec" if "/specs/" in path else Path(path).stem)
        return s.fmt, s.rules
    read = lambda p, v: store.read(p, v).content          # noqa: E731
    signed = SignedResolver({"intent": "file:c/intent.md@1"}, read, schema_of)
    own = SignedResolver({"specs": ["file:c/specs/REQ-1.md@1"]}, read, schema_of)
    assert own.document("specs/REQ-1").complete is False          # alone: the intent is unknown
    own = SignedResolver({"specs": ["file:c/specs/REQ-1.md@1"]}, read, schema_of)
    layered = LayeredResolver(own, signed)
    own.nested = layered
    assert layered.document("specs/REQ-1").complete is True


def test_layered_resolver_prefers_the_first_layer():
    a, b = Resolved(blocks=["REQ-1"]), Resolved(blocks=["REQ-2"])
    lr = LayeredResolver(MapResolver({"requirements": a}), MapResolver({"requirements": b,
                                                                       "intent": b}))
    assert lr.document("requirements") is a and lr.document("intent") is b
    assert lr.document("spec") is None


def test_json_ids():
    data = {"selected": [{"id": "F-1"}, {"id": "F-2"}, {"x": 1}], "a": {"b": "c"}}
    assert json_ids(data, "$.selected[*].id") == ["F-1", "F-2"]
    assert json_ids(data, "$.a.b") == ["c"]
    with pytest.raises(RuleError):
        json_ids(data, "selected")


# ------------------------------------------------------------------------- the registry
def test_structured_schemas_need_a_resolver_in_the_store():
    errs = REG.validate("requirements", REQS)
    assert errs and "references to other documents" in errs[0]
    assert REG.validate("requirements", REQS, resolver=intent_resolver()) == []
    assert REG.validate("intent", INTENT, resolver=MapResolver({})) == []


def test_legion_assets_ship_the_drafting_schemas():
    """Every drafted document type is bound to its structured schema (M4.2, M4.3)."""
    assert {"intent", "feedback", "interview", "spec"} <= set(ASSETS.schemas)
    assert ASSETS.bound("changes/c1/tickets/explore/intent.md") == "intent"
    assert ASSETS.bound("changes/c1/tickets/intake/feedback/1.md") == "feedback"
    assert ASSETS.bound("changes/c1/tickets/design/spec.md") == "spec"
    for name in ("intent", "requirements", "delta-spec", "spec", "feedback"):
        assert ASSETS.get(name).rules is not None, name


def test_issues_api_reports_structured_issues():
    got = REG.issues("intent", INTENT.replace("## Why", "## Reasons"), resolver=MapResolver({}))
    assert got[0].to_dict()["code"] == "unknown_section"
    assert REG.issues("markdown", "anything") == []


@pytest.mark.parametrize("body,why", [
    ({"sections": [{"key": "a", "heading": "A", "format": "poem"}]}, "poem"),
    ({"sections": [{"key": "a", "heading": "A", "format": "prose", "item_id": "X"}]}, "format list"),
    ({"sections": [{"key": "a", "heading": "A", "format": "table"}]}, "columns"),
    ({"sections": [{"key": "a", "heading": "A", "format": "choice"}]}, "enum"),
    ({"sections": [{"key": "a", "heading": "A", "format": "technical"}]}, "author agent"),
    ({"sections": [{"key": "a", "heading": "A", "format": "list", "item_id": "X",
                    "item_ref": {"doc": "intent", "sections": ["s"]}}]}, "not both"),
    ({"sections": [{"key": "a", "heading": "A", "format": "list"},
                   {"key": "a", "heading": "B", "format": "list"}]}, "unique"),
    ({"sections": [{"key": "a", "heading": "A", "format": "list"}],
      "completeness": [{"rule": "covers", "targets": {"doc": "x", "sections": ["s"]},
                        "by": ["a"], "message": "m"}]}, "reference list"),
    ({"sections": [{"key": "a", "heading": "A", "format": "prose", "after_repeat": True}]},
     "needs a repeat"),
])
def test_bad_rule_files_are_refused(body, why):
    with pytest.raises(RuleError, match=why):
        MarkdownRules("bad", {"x-format": "markdown"} | body)


def test_registry_refuses_a_bad_rule_file(tmp_path):
    (tmp_path / "bindings.yaml").write_text("- {pattern: '*', schema: bad}\n")
    (tmp_path / "bad.json").write_text(json.dumps(
        {"x-format": "markdown", "sections": [{"key": "a", "heading": "A", "format": "poem"}]}))
    with pytest.raises(SchemaError, match="bad.json"):
        SchemaRegistry(tmp_path)
