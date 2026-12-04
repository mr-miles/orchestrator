"""Structured markdown rule files: ``sections``, ``repeat`` and ``completeness``
(docs/drafting-workspace/04-schema-format.md).

A rule file with ``"x-format": "markdown"`` and ``sections`` or ``repeat`` describes a **closed**
document: a ``# title``, the declared ``## `` sections in order, and optionally repeating blocks
(``## REQ-4 — title`` with one ``### `` sub-section per field). Each section has a format
(prose, list, table, choice, technical); list items may carry ids (``**O-2**``) or be typed
references to items of other documents (``item_ref``).

Rules come in two levels:

* **valid** – checked on every write: structure, formats, ids, and references that resolve in
  the sections being written. An invalid write is refused.
* **complete** – checked to publish: required sections filled, minimum counts, coverage across
  documents, and no dangling (stale) references anywhere.

Documents are parsed into a markdown-it token tree; nothing here matches regexes over raw
markdown except item ids at the start of a list item's source. Cross-document rules read other
documents through a :class:`Resolver`: the store's resolves the change's **signed** versions,
the drafting component's its drafts.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from jsonschema import Draft202012Validator
from markdown_it import MarkdownIt
from markdown_it.token import Token

INVALID, INCOMPLETE = "invalid", "incomplete"
VALID, COMPLETE = "valid", "complete"
MAX_SECTION_CHARS = 20_000
ID_RE = r"[A-Z][A-Z0-9]*-[1-9][0-9]*"
REF_ITEM = re.compile(rf"^({ID_RE})(?:\s+—\s+(\S.*))?$", re.S)
EM_DASH = " — "

_md = MarkdownIt("commonmark").enable("table")


class RuleError(Exception):
    """A rule file that doesn't follow the format (raised when it is loaded)."""


@dataclass(frozen=True)
class Issue:
    """One problem with a document. ``message`` is plain language a non-technical user can read;
    ``code`` is for programs. ``section`` is a section key (``outcomes``, ``REQ-4.statement``)."""
    level: str                 # invalid | incomplete
    code: str
    message: str
    section: str | None = None
    line: int | None = None    # 1-based, in the whole document

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None}


# ------------------------------------------------------------------------------------ resolver
@dataclass
class Resolved:
    """What a cross-document rule needs from another document: its live item ids by section
    (markdown), its repeat block ids, or its data (JSON); and whether it is complete."""
    sections: dict[str, list[str]] = field(default_factory=dict)
    blocks: list[str] = field(default_factory=list)
    data: Any = None
    complete: bool = True

    def ids(self, sections: Iterable[str] | None = None, path: str | None = None) -> list[str]:
        if path is not None:
            return json_ids(self.data, path)
        keys = self.sections if sections is None else sections
        return [i for k in keys for i in self.sections.get(k, [])]


class Resolver(Protocol):
    def document(self, doc: str) -> Resolved | None:
        """The change's document ``doc`` (a document type such as ``intent``, or
        ``specs/REQ-4``), or None if the change has none."""


class MapResolver:
    """Resolves from ready-made :class:`Resolved` values (tests, and layering)."""

    def __init__(self, docs: Mapping[str, Resolved]):
        self.docs = dict(docs)

    def document(self, doc: str) -> Resolved | None:
        return self.docs.get(doc)


class LayeredResolver:
    """The first resolver that knows ``doc`` wins: e.g. a publish run's own new versions over
    the signed ones."""

    def __init__(self, *layers: Resolver):
        self.layers = layers

    def document(self, doc: str) -> Resolved | None:
        for r in self.layers:
            if (d := r.document(doc)) is not None:
                return d
        return None


_JP_PART = re.compile(r"\.([A-Za-z_][A-Za-z0-9_-]*)|\[\*\]")


def json_ids(data: Any, path: str) -> list[str]:
    """The string values at ``path`` in a small JSONPath subset: ``$``, ``.key``, ``[*]``
    (``$.selected[*].id``)."""
    if not path.startswith("$"):
        raise RuleError(f"JSON path must start with $: {path!r}")
    rest, nodes = path[1:], [data]
    while rest:
        m = _JP_PART.match(rest)
        if not m:
            raise RuleError(f"unsupported JSON path {path!r}")
        rest = rest[m.end():]
        if m.group(1) is not None:
            nodes = [n[m.group(1)] for n in nodes if isinstance(n, dict) and m.group(1) in n]
        else:
            nodes = [x for n in nodes if isinstance(n, list) for x in n]
    return [n for n in nodes if isinstance(n, str)]


def _check_json_path(path: str) -> None:
    json_ids(None, path)


# ------------------------------------------------------------------------------- rule format
_REF = {
    "type": "object", "additionalProperties": False, "required": ["doc"],
    "properties": {
        "doc": {"type": "string", "minLength": 1},
        "sections": {"type": "array", "items": {"type": "string"}, "minItems": 1},
        "ids": {"type": "string"},
        "note": {"enum": ["required", "optional"]},
        "note_ids": {"type": "string"},
    },
    "oneOf": [{"required": ["sections"]}, {"required": ["ids"]}],
}
_SECTION_PROPS = {
    "key": {"type": "string", "pattern": "^[a-z][a-z0-9_]*$"},
    "heading": {"type": "string", "minLength": 1},
    "label": {"type": "string", "minLength": 1},
    "required": {"type": "boolean"},
    "format": {"enum": ["prose", "list", "table", "choice", "technical"]},
    "author": {"enum": ["any", "agent"]},
    "after_repeat": {"type": "boolean"},
    "guidance": {"type": "string"},
    "item_id": {"type": "string", "pattern": "^[A-Z][A-Z0-9]*$"},
    "item_ref": _REF,
    "min_items": {"type": "integer", "minimum": 0},
    "max_items": {"type": "integer", "minimum": 1},
    "columns": {"type": "array", "minItems": 1, "items": {
        "type": "object", "additionalProperties": False, "required": ["name"],
        "properties": {"name": {"type": "string", "minLength": 1}, "required": {"type": "boolean"}}}},
    "min_rows": {"type": "integer", "minimum": 0},
    "enum": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
}
RULE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["x-format"],
    "properties": {
        "x-format": {"const": "markdown"},
        "description": {"type": "string"},
        "title": {"type": "object", "additionalProperties": False,
                  "properties": {"required": {"type": "boolean"}}},
        "sections": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["key", "heading", "format"],
            "properties": {k: v for k, v in _SECTION_PROPS.items() if k != "label"}}},
        "repeat": {"type": "object", "additionalProperties": False, "required": ["id", "fields"],
                   "properties": {
                       "id": {"type": "string", "pattern": "^[A-Z][A-Z0-9]*$"},
                       "min": {"type": "integer", "minimum": 0},
                       "fields": {"type": "array", "minItems": 1, "items": {
                           "type": "object", "additionalProperties": False,
                           "required": ["key", "label", "format"],
                           "properties": {k: v for k, v in _SECTION_PROPS.items()
                                          if k not in ("heading", "after_repeat")}}}}},
        "completeness": {"type": "array", "items": {"oneOf": [
            {"type": "object", "additionalProperties": False,
             "required": ["rule", "targets", "by", "message"],
             "properties": {"rule": {"const": "covers"}, "targets": _REF,
                            "by": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                            "when": {"const": "doc_exists"}, "message": {"type": "string"}}},
            {"type": "object", "additionalProperties": False,
             "required": ["rule", "for_each", "doc", "message"],
             "properties": {"rule": {"const": "has_doc"},
                            "for_each": {"type": "object", "additionalProperties": False,
                                         "required": ["doc", "repeat"],
                                         "properties": {"doc": {"type": "string"},
                                                        "repeat": {"type": "string"}}},
                            "doc": {"type": "string", "pattern": r"\{id\}"},
                            "when": {"const": "doc_exists"}, "message": {"type": "string"}}},
        ]}},
        "required_headings": {"type": "array", "items": {"type": "string"}},
        "required_patterns": {"type": "array", "items": {"type": "string"}},
        "pattern_descriptions": {"type": "array", "items": {"type": "string"}},
    },
    "additionalProperties": False,
}
_RULE_VALIDATOR = Draft202012Validator(RULE_SCHEMA)


@dataclass(frozen=True)
class Part:
    """A fixed section or a repeat field, as declared."""
    key: str
    title: str                     # the heading (sections) or label (fields)
    fmt: str
    required: bool
    rule: dict


def is_structured(body: Mapping) -> bool:
    return body.get("x-format") == "markdown" and ("sections" in body or "repeat" in body)


# ------------------------------------------------------------------------------------ parsing
@dataclass
class _Text:
    """A section's or field's body as written."""
    key: str
    part: Part
    body: str
    line: int                      # 1-based line of its heading
    present: bool = True


@dataclass
class _Block:
    id: str
    title: str
    line: int
    fields: dict[str, _Text] = field(default_factory=dict)


@dataclass
class Parsed:
    title: str | None
    sections: dict[str, _Text]
    blocks: list[_Block]
    issues: list[Issue]


def normalise(content: str) -> str:
    return unicodedata.normalize("NFC", content.replace("\r\n", "\n").replace("\r", "\n"))


def _heading_text(tokens: list[Token], i: int) -> str:
    return tokens[i + 1].content.strip() if i + 1 < len(tokens) else ""


class MarkdownRules:
    """One structured rule file. :meth:`validate` checks a document against it."""

    def __init__(self, name: str, body: Mapping):
        self.name = name
        self.body = body
        errs = sorted(_RULE_VALIDATOR.iter_errors(body), key=lambda e: list(e.absolute_path))
        if errs:
            e = errs[0]
            where = "/".join(str(x) for x in e.absolute_path) or "(root)"
            raise RuleError(f"{name}: {where}: {e.message}")
        self.title_required = bool(body.get("title", {}).get("required", False))
        self.fixed = [self._part(s, s["heading"]) for s in body.get("sections", [])]
        rep = body.get("repeat")
        self.repeat_id: str | None = rep["id"] if rep else None
        self.repeat_min: int = rep.get("min", 0) if rep else 0
        self.fields = [self._part(f, f["label"]) for f in rep["fields"]] if rep else []
        self.before = [p for p in self.fixed if not p.rule.get("after_repeat")]
        self.after = [p for p in self.fixed if p.rule.get("after_repeat")]
        self.completeness: list[dict] = list(body.get("completeness", []))
        keys = [p.key for p in self.fixed] + [f"repeat.{p.key}" for p in self.fields]
        if len(set(keys)) != len(keys):
            raise RuleError(f"{name}: section and field keys must be unique")
        for p in self.fixed + self.fields:
            self._check_part(p)
        if self.after and not rep:
            raise RuleError(f"{name}: after_repeat needs a repeat")
        for c in self.completeness:
            if c["rule"] == "covers":
                for b in c["by"]:
                    p = self._ref_part(b)
                    if p is None or "item_ref" not in p.rule:
                        raise RuleError(f"{name}: covers.by {b!r} is not a reference list here")
                if "ids" in c["targets"]:
                    _check_json_path(c["targets"]["ids"])

    def _part(self, s: Mapping, title: str) -> Part:
        return Part(s["key"], title, s["format"], bool(s.get("required", False)), dict(s))

    def _check_part(self, p: Part) -> None:
        r, where = p.rule, f"{self.name}: {p.key}"
        list_keys = {"item_id", "item_ref", "min_items", "max_items"}
        if p.fmt != "list" and list_keys & r.keys():
            raise RuleError(f"{where}: {sorted(list_keys & r.keys())} need format list")
        if "item_id" in r and "item_ref" in r:
            raise RuleError(f"{where}: a list has item ids or references, not both")
        if (p.fmt == "table") != ("columns" in r):
            raise RuleError(f"{where}: columns go with format table, and it needs them")
        if p.fmt != "table" and "min_rows" in r:
            raise RuleError(f"{where}: min_rows needs format table")
        if (p.fmt == "choice") != ("enum" in r):
            raise RuleError(f"{where}: enum goes with format choice, and it needs one")
        if p.fmt == "technical" and r.get("author") != "agent":
            raise RuleError(f"{where}: technical sections are author agent")
        ref = r.get("item_ref")
        if ref and "ids" in ref:
            _check_json_path(ref["ids"])
        if ref and "note_ids" in ref:
            target = next((q for q in self.fixed + self.fields if q.key == ref["note_ids"]), None)
            if target is None or "item_id" not in target.rule:
                raise RuleError(f"{where}: note_ids must name a list with item ids in this document")

    def _ref_part(self, by: str) -> Part | None:
        if by.startswith("repeat."):
            return next((p for p in self.fields if p.key == by[7:]), None)
        return next((p for p in self.fixed if p.key == by), None)

    @property
    def cross_document(self) -> bool:
        """Whether checking needs other documents (a resolver)."""
        return bool(self.completeness) or any(
            "item_ref" in p.rule and p.rule["item_ref"].get("doc") for p in self.fixed + self.fields)

    def part(self, key: str) -> Part | None:
        """The rule of a section key: a fixed section (``outcomes``) or a block field
        (``REQ-4.statement``)."""
        if "." in key and self.repeat_id:
            bid, fkey = key.split(".", 1)
            if re.fullmatch(rf"{self.repeat_id}-[1-9][0-9]*", bid):
                return next((p for p in self.fields if p.key == fkey), None)
            return None
        return next((p for p in self.fixed if p.key == key), None)

    def section_items(self, key: str, body: str) -> list[str] | None:
        """A list section's items as written (their inline source), or None if ``body`` isn't
        a valid list of that section's format."""
        p = self.part(key)
        if p is None or p.fmt != "list":
            return None
        found = _check_format(_Text(key, p, normalise(body).strip("\n"), 0), [])
        return None if found is None else [src for src, _ in found[1]]

    def render(self, title: str | None, values: Mapping[str, str],
               blocks: Iterable[tuple[str, str]] = ()) -> str:
        """The canonical document: the title, then every non-empty section in schema order,
        repeat blocks (``(id, title)``) with their non-empty fields between the fixed sections
        and those marked ``after_repeat``."""
        out = [f"# {title}"] if title else []

        def add(heading: str, body: str | None) -> None:
            if body and body.strip():
                out.extend([heading, body.strip("\n")])
        for p in self.before:
            add(f"## {p.title}", values.get(p.key))
        for bid, btitle in blocks:
            out.append(f"## {bid}{EM_DASH}{btitle}")
            for f in self.fields:
                add(f"### {f.title}", values.get(f"{bid}.{f.key}"))
        for p in self.after:
            add(f"## {p.title}", values.get(p.key))
        return "\n\n".join(out) + "\n"

    def section_keys(self, block_ids: Iterable[str] = ()) -> list[str]:
        """Every section key in document order, for the given repeat blocks."""
        return ([p.key for p in self.before]
                + [f"{b}.{f.key}" for b in block_ids for f in self.fields]
                + [p.key for p in self.after])

    # ---------------------------------------------------------------------------- parse
    def parse(self, content: str) -> Parsed:
        """Split a document into its title, sections and blocks, with structural issues."""
        text = normalise(content)
        lines = text.split("\n")
        tokens = _md.parse(text)
        issues: list[Issue] = []
        # top-level headings are the only candidates for boundaries
        heads = [(int(t.tag[1]), t.map[0], _heading_text(tokens, i))
                 for i, t in enumerate(tokens) if t.type == "heading_open" and t.level == 0]
        by_heading = {p.title: p for p in self.fixed}
        block_re = (re.compile(rf"^{self.repeat_id}-([1-9][0-9]*){EM_DASH}(\S.*)$")
                    if self.repeat_id else None)
        fields_by_label = {p.title: p for p in self.fields}

        title, cursor = None, 0
        # ---- title
        first = next((n for n, ln in enumerate(lines) if ln.strip()), None)
        h1s = [h for h in heads if h[0] == 1]
        if first is not None and heads and heads[0][1] == first and heads[0][0] == 1:
            title = heads[0][2] or None
            cursor = first + 1
            h1s = h1s[1:]
        if self.title_required and not title:
            issues.append(Issue(INVALID, "title_missing",
                                "The document must start with its title, as a '# ' line.", line=1))
        for h in h1s:
            issues.append(Issue(INVALID, "heading_level",
                                "A document has only one title.", line=h[1] + 1))

        # ---- boundaries: h2 always; h3 inside a repeat block
        sections: dict[str, _Text] = {}
        blocks: list[_Block] = []
        order: list[tuple[int, str]] = []      # (phase position, key) as encountered
        phase = {p.key: i for i, p in enumerate(self.before)}
        nb = len(self.before)
        phase.update({p.key: nb + 1 + i for i, p in enumerate(self.after)})
        # ("section", _Text) | ("block", _Block) | ("field", (_Block, _Text))
        current: tuple[str, Any] | None = None
        start_body = cursor

        def close(end: int) -> None:
            if current is None:
                if any(ln.strip() for ln in lines[start_body:end]):
                    issues.append(Issue(INVALID, "unknown_section",
                                        "Text before the first section isn't allowed.",
                                        line=start_body + 1))
                return
            kind, obj = current
            body = "\n".join(lines[start_body:end]).strip("\n")
            if kind == "section":
                obj.body = body
            elif kind == "field":
                obj[1].body = body
            elif body.strip():   # text between a block heading and its first field
                issues.append(Issue(INVALID, "unknown_section",
                                    f"Text in {obj.id} must go under one of its parts.",
                                    section=obj.id, line=start_body + 1))

        in_block: _Block | None = None
        for lvl, ln, txt in heads:
            if ln < cursor or lvl == 1:
                continue
            if lvl == 2:
                close(ln)
                start_body = ln + 1
                m = block_re.match(txt) if block_re else None
                if m:
                    bid = f"{self.repeat_id}-{m.group(1)}"
                    b = _Block(bid, m.group(2).strip(), ln + 1)
                    if any(x.id == bid for x in blocks):
                        issues.append(Issue(INVALID, "id_duplicate", f"{bid} appears twice.",
                                            section=bid, line=ln + 1))
                    blocks.append(b)
                    in_block, current = b, ("block", b)
                    order.append((nb, bid))
                    continue
                in_block = None
                if block_re and txt.startswith(f"{self.repeat_id}-"):
                    issues.append(Issue(INVALID, "format_mismatch",
                                        f"Headings of this kind look like "
                                        f"'{self.repeat_id}-4{EM_DASH}A short title'.", line=ln + 1))
                    current = None
                    continue
                p = by_heading.get(txt)
                if p is None:
                    issues.append(Issue(INVALID, "unknown_section",
                                        f"'{txt}' isn't a section of this document.", line=ln + 1))
                    current = ("section", _Text("?", Part("?", txt, "technical", False, {}), "", ln + 1))
                    continue
                if p.key in sections:
                    issues.append(Issue(INVALID, "section_order", f"'{txt}' appears twice.",
                                        section=p.key, line=ln + 1))
                t = _Text(p.key, p, "", ln + 1)
                sections[p.key] = t
                current = ("section", t)
                order.append((phase[p.key], p.key))
            elif lvl == 3 and in_block is not None:
                close(ln)
                start_body = ln + 1
                p = fields_by_label.get(txt)
                if p is None:
                    issues.append(Issue(INVALID, "unknown_section",
                                        f"'{txt}' isn't a part of {in_block.id}.",
                                        section=in_block.id, line=ln + 1))
                    current = ("section", _Text("?", Part("?", txt, "technical", False, {}), "", ln + 1))
                    continue
                key = f"{in_block.id}.{p.key}"
                if p.key in in_block.fields:
                    issues.append(Issue(INVALID, "section_order", f"'{txt}' appears twice in {in_block.id}.",
                                        section=key, line=ln + 1))
                labels = [f.title for f in self.fields]
                prev = [labels.index(f.part.title) for f in in_block.fields.values()]
                if prev and labels.index(txt) < max(prev):
                    issues.append(Issue(INVALID, "section_order",
                                        f"'{txt}' is out of order in {in_block.id}.",
                                        section=key, line=ln + 1))
                t = _Text(key, p, "", ln + 1)
                in_block.fields[p.key] = t
                current = ("field", (in_block, t))
        close(len(lines))

        last = -1
        for pos, key in order:
            if pos < last:
                issues.append(Issue(INVALID, "section_order",
                                    f"'{self._title_of(key)}' is out of order.", section=key))
            last = max(last, pos)
        return Parsed(title, sections, blocks, issues)

    def _title_of(self, key: str) -> str:
        p = next((p for p in self.fixed if p.key == key), None)
        return p.title if p else key

    # ------------------------------------------------------------------------- validate
    def validate(self, content: str, *, level: str = COMPLETE, sections: Iterable[str] | None = None,
                 resolver: Resolver | None = None, retired: Iterable[str] = ()) -> list[Issue]:
        """Check ``content``. ``level``: ``valid`` (every write) or ``complete`` (publish; also
        returns the invalid issues). ``sections``: the section keys being written – references
        are checked (invalid) only there; elsewhere a dangling one is ``ref_stale`` (complete).
        None checks every reference as written. ``retired``: ids never to be reused."""
        if level not in (VALID, COMPLETE):
            raise ValueError(level)
        parsed = self.parse(content)
        issues = list(parsed.issues)
        written = None if sections is None else set(sections)
        retired = set(retired)
        texts = self._texts(parsed)
        own_ids: dict[str, list[str]] = {}
        refs: dict[str, list[tuple[str, str | None, int]]] = {}

        for key, t in texts.items():
            if len(t.body) > MAX_SECTION_CHARS:
                issues.append(Issue(INVALID, "too_large",
                                    f"{t.part.title} is too long (over {MAX_SECTION_CHARS:,} characters).",
                                    section=key, line=t.line))
                continue
            found = _check_format(t, issues)
            if found is None:
                continue
            kind, items = found
            p = t.part
            if p.fmt == "list":
                if "max_items" in p.rule and len(items) > p.rule["max_items"]:
                    issues.append(Issue(INVALID, "max_items",
                                        f"{p.title} can have at most {p.rule['max_items']} items.",
                                        section=key, line=t.line))
                if "item_id" in p.rule:
                    own_ids[key] = self._item_ids(t, items, p.rule["item_id"], retired, issues)
                elif "item_ref" in p.rule:
                    refs[key] = self._ref_items(t, items, p.rule["item_ref"], issues)
            # complete-level counts, for sections that have content (empty ones: required_empty)
            if level == COMPLETE and kind != "empty":
                n = len(items)
                if p.fmt == "list" and n < p.rule.get("min_items", 0):
                    issues.append(Issue(INCOMPLETE, "min_items",
                                        f"{p.title} needs at least {p.rule['min_items']} "
                                        f"{'item' if p.rule['min_items'] == 1 else 'items'}.",
                                        section=key))
                if p.fmt == "table" and n < p.rule.get("min_rows", 0):
                    issues.append(Issue(INCOMPLETE, "min_rows",
                                        f"{p.title} needs at least {p.rule['min_rows']} "
                                        f"{'row' if p.rule['min_rows'] == 1 else 'rows'}.",
                                        section=key))

        for b in parsed.blocks:
            if b.id in retired:
                issues.append(Issue(INVALID, "id_retired",
                                    f"{b.id} was removed earlier; its id can't be used again.",
                                    section=b.id, line=b.line))

        # references
        for key, items in refs.items():
            t = texts[key]
            ref = t.part.rule["item_ref"]
            target = resolver.document(ref["doc"]) if resolver is not None else None
            live = (target.ids(ref.get("sections"), ref.get("ids")) if target is not None else [])
            anywhere = (target.ids(path=ref["ids"]) if target is not None and "ids" in ref
                        else target.ids() if target is not None else [])
            strict = written is None or key in written
            note_ids = ref.get("note_ids")
            own = set(self._own_ids(note_ids, own_ids, texts)) if note_ids else set()
            for rid, note, line in items:
                bad = None
                if resolver is None:
                    pass
                elif rid not in live:
                    bad = (("ref_not_allowed", f"{rid} can't be used in {t.part.title}.")
                           if rid in anywhere
                           else ("ref_unresolved", f"{rid} doesn't exist in the {ref['doc']}."))
                if bad:
                    self._ref_issue(issues, strict, level, bad, rid, key, line)
                if note_ids and note:
                    for nid in [x.strip() for x in note.split(",")]:
                        if nid not in own:
                            self._ref_issue(issues, strict, level,
                                            ("ref_unresolved", f"{nid} doesn't exist in this document."),
                                            nid, key, line)

        if level == COMPLETE:
            for key, t in texts.items():
                if t.part.required and not t.body.strip():
                    issues.append(Issue(INCOMPLETE, "required_empty",
                                        f"{t.part.title} hasn't been written yet.", section=key))
            if self.repeat_id and len(parsed.blocks) < self.repeat_min:
                issues.append(Issue(INCOMPLETE, "repeat_min",
                                    f"At least {self.repeat_min} {self.repeat_id} "
                                    f"{'entry is' if self.repeat_min == 1 else 'entries are'} needed."))
            issues += self._completeness(refs, resolver)
        return [i for i in issues if level == COMPLETE or i.level == INVALID]

    def _texts(self, parsed: Parsed) -> dict[str, _Text]:
        """Every declared section and field, present or not, by key, in document order."""
        out: dict[str, _Text] = {}

        def put(ps: list[Part]):
            for p in ps:
                out[p.key] = parsed.sections.get(p.key) or _Text(p.key, p, "", 0, present=False)
        put(self.before)
        for b in parsed.blocks:
            for f in self.fields:
                key = f"{b.id}.{f.key}"
                out[key] = b.fields.get(f.key) or _Text(key, f, "", b.line, present=False)
        put(self.after)
        return out

    def _own_ids(self, key: str, own_ids: dict[str, list[str]], texts: dict[str, _Text]) -> list[str]:
        if key in own_ids:
            return own_ids[key]
        return [i for k, v in own_ids.items() if k.endswith(f".{key}") for i in v]

    @staticmethod
    def _ref_issue(issues, strict, level, bad, rid, key, line):
        if strict:
            issues.append(Issue(INVALID, bad[0], bad[1], section=key, line=line))
        elif level == COMPLETE:
            issues.append(Issue(INCOMPLETE, "ref_stale",
                                f"{rid} no longer exists: pick again.", section=key, line=line))

    def _item_ids(self, t: _Text, items, prefix: str, retired: set[str],
                  issues: list[Issue]) -> list[str]:
        rx = re.compile(rf"^\*\*({prefix}-[1-9][0-9]*)\*\*\s+\S")
        ids: list[str] = []
        for src, line in items:
            m = rx.match(src)
            if not m:
                issues.append(Issue(INVALID, "id_missing",
                                    f"Each item in {t.part.title} starts with its id, like **{prefix}-1**.",
                                    section=t.key, line=line))
                continue
            i = m.group(1)
            if i in ids:
                issues.append(Issue(INVALID, "id_duplicate", f"{i} appears twice.",
                                    section=t.key, line=line))
            if i in retired:
                issues.append(Issue(INVALID, "id_retired",
                                    f"{i} was removed earlier; its id can't be used again.",
                                    section=t.key, line=line))
            ids.append(i)
        return ids

    def _ref_items(self, t: _Text, items, ref: Mapping, issues: list[Issue]):
        out = []
        for src, line in items:
            m = REF_ITEM.match(src.strip())
            if not m:
                issues.append(Issue(INVALID, "format_mismatch",
                                    f"Each item in {t.part.title} is an id, optionally followed by "
                                    f"'{EM_DASH.strip()}' and a note.", section=t.key, line=line))
                continue
            rid, note = m.group(1), m.group(2)
            if ref.get("note") == "required" and not note:
                issues.append(Issue(INVALID, "format_mismatch",
                                    f"{rid} needs a note after '{EM_DASH.strip()}' saying why.",
                                    section=t.key, line=line))
            if "note_ids" in ref and note and not re.fullmatch(rf"{ID_RE}(\s*,\s*{ID_RE})*", note):
                issues.append(Issue(INVALID, "format_mismatch",
                                    f"After {rid}, list the ids it is checked by, separated by commas.",
                                    section=t.key, line=line))
                note = None
            out.append((rid, note, line))
        return out

    def _completeness(self, refs, resolver: Resolver | None) -> list[Issue]:
        out = []
        for c in self.completeness:
            if c["rule"] == "covers":
                tgt = c["targets"]
                doc = resolver.document(tgt["doc"]) if resolver is not None else None
                if doc is None:
                    if c.get("when") != "doc_exists":
                        out.append(Issue(INCOMPLETE, "coverage", c["message"]))
                    continue
                want = doc.ids(tgt.get("sections"), tgt.get("ids"))
                cited = set()
                for b in c["by"]:
                    for key, items in refs.items():
                        if key == b or (b.startswith("repeat.") and key.endswith("." + b[7:])):
                            cited |= {rid for rid, _, _ in items}
                missing = [i for i in want if i not in cited]
                if missing:
                    out.append(Issue(INCOMPLETE, "coverage",
                                     f"{c['message']} Not yet covered: {', '.join(missing)}."))
            else:   # has_doc
                fe = c["for_each"]
                src = resolver.document(fe["doc"]) if resolver is not None else None
                if src is None:
                    if c.get("when") != "doc_exists":
                        out.append(Issue(INCOMPLETE, "has_doc", c["message"]))
                    continue
                lacking = []
                for bid in src.blocks:
                    if not bid.startswith(fe["repeat"] + "-"):
                        continue
                    d = resolver.document(c["doc"].format(id=bid))
                    if d is None or not d.complete:
                        lacking.append(bid)
                if lacking:
                    out.append(Issue(INCOMPLETE, "has_doc",
                                     f"{c['message']} Not yet done: {', '.join(lacking)}."))
        return out

    # ---------------------------------------------------------------------------- items
    def items(self, content: str) -> Resolved:
        """The live item ids by section key and the block ids of a document, for resolvers.
        Items that don't parse are left out."""
        parsed = self.parse(content)
        out = Resolved(blocks=[b.id for b in parsed.blocks])
        for key, t in self._texts(parsed).items():
            p = t.part
            if p.fmt != "list" or "item_id" not in p.rule:
                continue
            found = _check_format(t, [])
            if not found:
                continue
            rx = re.compile(rf"^\*\*({p.rule['item_id']}-[1-9][0-9]*)\*\*\s")
            ids = [m.group(1) for src, _ in found[1] if (m := rx.match(src))]
            out.sections[p.key if "." not in key else key] = ids
        return out


# ----------------------------------------------------------------------------- formats
_INLINE_OK = {"text", "softbreak", "hardbreak", "strong_open", "strong_close", "em_open",
              "em_close", "code_inline", "link_open", "link_close"}


def _inline_problem(tok: Token) -> str | None:
    for c in tok.children or []:
        if c.type == "image":
            return "Images aren't allowed."
        if c.type == "html_inline":
            return "HTML isn't allowed."
        if c.type not in _INLINE_OK:
            return "This formatting isn't allowed here."
    return None


def _bad(t: _Text, issues: list[Issue], code: str, msg: str, tok: Token | None = None) -> None:
    line = t.line + 1 + tok.map[0] if tok is not None and tok.map else t.line
    issues.append(Issue(INVALID, code, msg, section=t.key, line=line))


_BLOCK_NAMES = {"bullet_list_open": "lists", "ordered_list_open": "numbered lists",
                "table_open": "tables", "fence": "code blocks", "code_block": "code blocks",
                "html_block": "HTML", "hr": "dividing lines", "blockquote_open": "quotes",
                "heading_open": "headings"}


def _check_format(t: _Text, issues: list[Issue]):
    """Check one section's body against its format. Returns ``(kind, items)`` – list items as
    ``(source, line)``, table rows, or ``[]`` – or None when the format is broken."""
    body, p = t.body, t.part
    if not body.strip():
        return ("empty", [])
    n0 = len(issues)
    if p.fmt == "choice":
        val = body.strip()
        if "\n" in val or val not in p.rule["enum"]:
            _bad(t, issues, "choice_value",
                 f"{p.title} must be one of: {', '.join(p.rule['enum'])}.")
            return None
        return ("choice", [val])
    toks = _md.parse(body)
    top = [x for x in toks if x.level == 0]
    for x in toks:
        if x.type == "inline" and (why := _inline_problem(x)):
            _bad(t, issues, "format_mismatch", why, x)
            return None
    if p.fmt == "prose":
        for x in top:
            if x.type == "heading_open":
                _bad(t, issues, "heading_level", f"Headings can't go inside {p.title}.", x)
            elif x.type not in ("paragraph_open", "paragraph_close", "inline"):
                what = _BLOCK_NAMES.get(x.type, "this")
                _bad(t, issues, "format_mismatch",
                     f"{p.title} is plain paragraphs: {what} aren't allowed.", x)
        return None if len(issues) > n0 else ("prose", [])
    if p.fmt == "technical":
        for x in top:
            if x.type == "heading_open" and x.tag in ("h1", "h2"):
                _bad(t, issues, "heading_level", "Use ### or smaller headings here.", x)
            elif x.type == "fence" and not x.info.strip():
                _bad(t, issues, "format_mismatch", "Code blocks need a language, like ```ts.", x)
            elif x.type in ("code_block", "html_block", "blockquote_open", "hr"):
                _bad(t, issues, "format_mismatch",
                     f"{_BLOCK_NAMES[x.type].capitalize()} aren't allowed here; use a fenced code block "
                     "with a language for code." if x.type == "code_block"
                     else f"{_BLOCK_NAMES[x.type].capitalize()} aren't allowed here.", x)
        return None if len(issues) > n0 else ("technical", [])
    if p.fmt == "list":
        opens = [x for x in top if x.type.endswith("_open") or x.type in ("fence", "code_block",
                                                                         "html_block", "hr")]
        if [x.type for x in opens] != ["bullet_list_open"]:
            for x in opens:
                if x.type == "ordered_list_open":
                    _bad(t, issues, "format_mismatch", f"{p.title} uses bullets, not numbers.", x)
                elif x.type == "bullet_list_open":
                    _bad(t, issues, "format_mismatch", f"{p.title} is one list.", x)
                else:
                    what = _BLOCK_NAMES.get(x.type, "paragraphs")
                    _bad(t, issues, "format_mismatch",
                         f"{p.title} is one list: {what} aren't allowed.", x)
            if not opens:
                _bad(t, issues, "format_mismatch", f"{p.title} is a list: start each item with '- '.")
            return None
        items, cur, paras = [], None, 0
        for x in toks:
            if x.type == "list_item_open" and x.level == 1:
                cur, paras = x, 0
            elif x.type == "list_item_close" and x.level == 1:
                if paras == 0:
                    _bad(t, issues, "format_mismatch", "Empty items aren't allowed.", cur)
            elif x.level == 2 and x.type in ("bullet_list_open", "ordered_list_open"):
                _bad(t, issues, "list_nested", "Items can't contain sub-lists.", x)
            elif x.level == 2 and x.type == "paragraph_open":
                paras += 1
                if paras > 1:
                    _bad(t, issues, "format_mismatch", "Each item is a single paragraph.", x)
            elif x.level == 2 and x.type.endswith("_open") or x.level == 2 and x.type in (
                    "fence", "code_block", "html_block", "hr"):
                if x.type != "paragraph_open":
                    what = _BLOCK_NAMES.get(x.type, "this")
                    _bad(t, issues, "format_mismatch", f"Items can't contain {what}.", x)
            elif x.level == 3 and x.type == "inline" and paras == 1:
                items.append((x.content, t.line + 1 + x.map[0]))
        return None if len(issues) > n0 else ("list", items)
    if p.fmt == "table":
        opens = [x for x in top if x.type.endswith("_open") or x.type in ("fence", "code_block",
                                                                         "html_block", "hr")]
        if [x.type for x in opens] != ["table_open"]:
            _bad(t, issues, "format_mismatch", f"{p.title} is one table and nothing else.",
                 opens[0] if opens else None)
            return None
        cols = p.rule["columns"]
        rows, row, header, in_head = [], [], [], False
        for x in toks:
            if x.type == "thead_open":
                in_head = True
            elif x.type == "thead_close":
                in_head = False
            elif x.type == "tr_open":
                row = []
            elif x.type == "inline" and x.level == 4:
                row.append((x.content.strip(), x))
            elif x.type == "tr_close":
                (header.extend if in_head else rows.append)(row)
        if [h for h, _ in header] != [c["name"] for c in cols]:
            _bad(t, issues, "table_columns",
                 f"{p.title} has exactly these columns: {', '.join(c['name'] for c in cols)}.", opens[0])
            return None
        for r in rows:
            for (cell, tok), c in zip(r, cols, strict=False):
                if c.get("required") and not cell:
                    _bad(t, issues, "table_cell_empty", f"Every row needs a {c['name']}.", tok)
        return None if len(issues) > n0 else ("table", rows)
    raise RuleError(f"unknown format {p.fmt}")


# ----------------------------------------------------------------------------- resolvers
POINTER_RE = re.compile(r"^file:(?P<path>.+)@(?P<version>[0-9]+)$")


class SignedResolver:
    """Cross-document rules against the change's **signed** documents: the versions the root
    ticket's pointers hold (``name -> file:<path>@<version>`` or a list of them). Unsigned
    versions in the store – a failed or rejected publish – are never seen.

    ``doc`` is a pointer name (``intent``, ``requirements``, ``selection``), or a path-like
    name (``specs/REQ-4``) found among the list pointer named by its first segment."""

    def __init__(self, pointers: Mapping[str, Any], read: Callable[[str, int], str],
                 schema_of: Callable[[str], tuple[str, Any]], nested: Resolver | None = None):
        self.pointers = pointers
        # what a found document's own references resolve against (a layer of a
        # LayeredResolver: the whole stack, not just this layer); default: itself
        self.nested = nested
        self.read = read                # (path, version) -> content
        self.schema_of = schema_of      # path -> (format, MarkdownRules | None)
        self._cache: dict[str, Resolved | None] = {}
        self._busy: set[str] = set()

    def _ref(self, doc: str) -> tuple[str, int] | None:
        if "/" in doc:
            head = doc.split("/", 1)[0]
            refs = self.pointers.get(head)
            refs = refs if isinstance(refs, list) else [refs] if refs else []
            for r in refs:
                m = POINTER_RE.match(r or "")
                if m and m["path"].endswith(f"/{doc}.md"):
                    return m["path"], int(m["version"])
            return None
        r = self.pointers.get(doc)
        m = POINTER_RE.match(r) if isinstance(r, str) else None
        return (m["path"], int(m["version"])) if m else None

    def content(self, doc: str) -> str | None:
        """The signed version's text, or None."""
        ref = self._ref(doc)
        return self.read(*ref) if ref else None

    def document(self, doc: str) -> Resolved | None:
        if doc in self._cache:
            return self._cache[doc]
        ref = self._ref(doc)
        if ref is None or doc in self._busy:
            return None
        self._busy.add(doc)
        try:
            out = resolved_from(self.read(*ref), *self.schema_of(ref[0]), resolver=self.nested or self)
        finally:
            self._busy.discard(doc)
        self._cache[doc] = out
        return out


def resolved_from(content: str, fmt: str, rules: MarkdownRules | None,
                  resolver: Resolver | None = None) -> Resolved:
    """A document's content as a resolver sees it."""
    if fmt == "json":
        try:
            return Resolved(data=json.loads(content))
        except json.JSONDecodeError:
            return Resolved(complete=False)
    if rules is None:
        return Resolved()
    r = rules.items(content)
    r.complete = not rules.validate(content, level=COMPLETE, resolver=resolver)
    return r
