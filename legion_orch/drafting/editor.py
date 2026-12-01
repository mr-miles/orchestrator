"""Editor values: the browser's editors exchange structured values, never markdown
(docs/drafting-workspace 09 § Editors, 12 § Markdown in and out of the editor).

The controller is the one serialiser. :func:`to_editor` turns a section's canonical markdown into
the value its editor shows; :func:`from_editor` turns what the editor sends back into canonical
markdown, which the store then validates as any write. Values by section format:

* ``prose`` – a ProseMirror document: paragraphs of text nodes with the marks ``bold``,
  ``italic``, ``code`` and ``link`` (TipTap's JSON).
* ``list`` – ``{"items": [{"id": "O-2" | None, "content": [inline]}]}``; new items have no id
  (the store assigns one). With ``item_ref``: ``{"items": [{"ref": "O-2", "note": str | None}]}``.
* ``table`` – ``{"rows": [[inline, …], …]}`` with exactly the declared columns.
* ``choice`` – ``{"value": str | None}``.

``inline`` is a list of ProseMirror text nodes. ``technical`` sections and those written by the
agent have no editor.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from markdown_it import MarkdownIt

from ..store.mdrules import EM_DASH, REF_ITEM, Part, normalise
from .model import DraftError

_md = MarkdownIt("commonmark").enable("table")
MARKS = ("link", "bold", "italic", "code")          # nesting order, outermost first
_DELIM = {"bold": "**", "italic": "*"}
_ESCAPE = re.compile(r"([\\`*_\[\]<>|])")
_LINE_START = re.compile(r"^(#{1,6}(?=\s|$)|[-+](?=\s|$)|\d{1,9}(?=[.)](?:\s|$))|=+$)")
_ENTITY = re.compile(r"&(?=#?[0-9A-Za-z]+;)")
_SAFE_HREF = re.compile(r"^(https?://|mailto:)", re.I)


def editable(part: Part) -> bool:
    return part.fmt != "technical" and part.rule.get("author") != "agent"


def describe(part: Part) -> dict:
    """What the editor needs from the rule: the format and its limits, in the rule's words."""
    keep = ("guidance", "columns", "enum", "item_id", "item_ref", "min_items", "max_items",
            "min_rows", "author")
    return {"format": part.fmt, "heading": part.title, "required": part.required,
            "editable": editable(part)} | {k: part.rule[k] for k in keep if k in part.rule}


# ===================================================================== markdown -> value
def _marks_of(stack: list[dict]) -> list[dict]:
    order = {m: i for i, m in enumerate(MARKS)}
    return sorted(stack, key=lambda m: order[m["type"]])


def inline_from_md(src: str) -> list[dict]:
    """Inline markdown source as ProseMirror text nodes (line breaks become spaces)."""
    toks = _md.parseInline(src)
    children = toks[0].children if toks else []
    out: list[dict] = []
    stack: list[dict] = []

    def text(t: str, extra: list[dict] = ()) -> None:
        if not t:
            return
        marks = _marks_of([*stack, *extra])
        if out and out[-1].get("marks", []) == marks:
            out[-1]["text"] += t
        else:
            out.append({"type": "text", "text": t} | ({"marks": marks} if marks else {}))
    for c in children or []:
        if c.type == "text":
            text(c.content)
        elif c.type in ("softbreak", "hardbreak"):
            text(" ")
        elif c.type == "code_inline":
            text(c.content, [{"type": "code"}])
        elif c.type == "strong_open":
            stack.append({"type": "bold"})
        elif c.type == "em_open":
            stack.append({"type": "italic"})
        elif c.type == "link_open":
            stack.append({"type": "link", "attrs": {"href": c.attrGet("href") or ""}})
        elif c.type in ("strong_close", "em_close", "link_close"):
            want = {"strong_close": "bold", "em_close": "italic", "link_close": "link"}[c.type]
            for i in range(len(stack) - 1, -1, -1):
                if stack[i]["type"] == want:
                    del stack[i]
                    break
        else:                                    # images, html: shown as their text
            text(c.content)
    return out


def _paragraphs(body: str) -> list[str]:
    toks = _md.parse(body)
    return [toks[i + 1].content for i, t in enumerate(toks)
            if t.type == "paragraph_open" and t.level == 0]


def to_editor(part: Part, body: str, items: list[str] | None = None) -> Any:
    """The editor's value for a section's markdown. ``items``: the list's item sources, as the
    rules parse them (the caller has them)."""
    body = normalise(body or "").strip("\n")
    if part.fmt == "prose":
        paras = _paragraphs(body) if body.strip() else []
        return {"type": "doc", "content": [
            {"type": "paragraph"} | ({"content": c} if (c := inline_from_md(p)) else {})
            for p in paras] or [{"type": "paragraph"}]}
    if part.fmt == "choice":
        return {"value": body.strip() or None}
    if part.fmt == "list":
        srcs = items if items is not None else []
        if "item_ref" in part.rule:
            out = []
            for s in srcs:
                m = REF_ITEM.match(s.strip())
                if m:
                    out.append({"ref": m.group(1), "note": " ".join((m.group(2) or "").split()) or None})
            return {"items": out}
        prefix = part.rule.get("item_id")
        rx = re.compile(rf"^\*\*({prefix}-[1-9][0-9]*)\*\*\s+(.*)$", re.S) if prefix else None
        out = []
        for s in srcs:
            m = rx.match(s) if rx else None
            out.append({"id": m.group(1) if m else None,
                        "content": inline_from_md(m.group(2) if m else s)})
        return {"items": out}
    if part.fmt == "table":
        toks = _md.parse(body) if body.strip() else []
        rows, row, in_head = [], [], False
        for x in toks:
            if x.type == "thead_open":
                in_head = True
            elif x.type == "thead_close":
                in_head = False
            elif x.type == "tr_open":
                row = []
            elif x.type == "inline" and x.level == 4:
                row.append(inline_from_md(x.content.strip()))
            elif x.type == "tr_close" and not in_head:
                rows.append(row)
        return {"rows": rows}
    raise DraftError("not_editable", f"{part.title} has no editor: comment to ask for a change.")


# ===================================================================== value -> markdown
def _escape(t: str) -> str:
    return _ENTITY.sub(r"\\&", _ESCAPE.sub(r"\\\1", t))


def _code(t: str) -> str:
    run = max((len(m) for m in re.findall(r"`+", t)), default=0)
    fence = "`" * (run + 1)
    pad = " " if t.startswith("`") or t.endswith("`") or (t.startswith(" ") and t.endswith(" ")
                                                          and t.strip()) else ""
    return f"{fence}{pad}{t}{pad}{fence}"


def _href(h: str) -> str:
    h = h.strip()
    if not _SAFE_HREF.match(h):
        raise DraftError("invalid", "Links must start with http://, https:// or mailto:.")
    return f"<{h}>" if re.search(r"[\s()<>]", h) else h


def _check_inline(nodes: Any) -> list[dict]:
    if not isinstance(nodes, list):
        raise DraftError("invalid", "The editor sent something that isn't text.")
    for n in nodes:
        if not isinstance(n, Mapping) or n.get("type") != "text" or not isinstance(n.get("text"), str):
            raise DraftError("invalid", "Only text with bold, italic, code and links fits here.")
        for m in n.get("marks") or []:
            if not isinstance(m, Mapping) or m.get("type") not in MARKS:
                raise DraftError("invalid", "Only bold, italic, code and links fit here.")
    return list(nodes)


def _merged(nodes: list[dict]) -> list[dict]:
    out: list[dict] = []
    nodes = [n | {"text": normalise(n["text"])} for n in nodes]      # NFC, as the store keeps it
    for n in nodes:
        marks = _marks_of(list(n.get("marks") or []))
        if out and out[-1].get("marks", []) == marks:
            out[-1] = out[-1] | {"text": out[-1]["text"] + n["text"]}
        elif n["text"]:
            out.append({"type": "text", "text": n["text"]} | ({"marks": marks} if marks else {}))
    return out


def _plain(nodes: list[dict], which: Any) -> list[dict]:
    """``nodes`` with bold and italic dropped from those ``which`` selects."""
    return [n | {"marks": [m for m in n.get("marks", []) if m["type"] not in _DELIM]}
            if which(i, n) else n for i, n in enumerate(nodes)]


def inline_to_md(nodes: Any) -> str:
    """ProseMirror text nodes as canonical inline markdown: marks opened and closed at their
    edges, whitespace kept outside the delimiters, text escaped. Markdown can't put ``*``
    against punctuation inside a word (``0**:**``); where a mark wouldn't come back as written,
    it is dropped rather than leaving stray asterisks: the words always survive."""
    nodes = _merged(_check_inline(nodes))
    want = inline_from_md(_inline_md(nodes))
    if _same(want, nodes):
        return _inline_md(nodes)
    edgy = _plain(nodes, lambda i, n: n["text"].strip() and (
        not n["text"].strip()[0].isalnum() or not n["text"].strip()[-1].isalnum()))
    if _same(inline_from_md(_inline_md(edgy)), edgy):
        return _inline_md(edgy)
    return _inline_md(_plain(nodes, lambda i, n: True))


def _same(got: list[dict], nodes: list[dict]) -> bool:
    """Whether markdown read back gives the nodes: every visible character with its marks."""
    def sig(ns: list[dict]) -> list[tuple]:
        return [(c, tuple(sorted(m["type"] for m in n.get("marks", []))))
                for n in ns for c in n["text"] if not c.isspace()]
    return sig(got) == sig(nodes)


def _inline_md(nodes: list[dict]) -> str:
    # split leading/trailing whitespace off marked runs so delimiters hug the text
    runs: list[tuple[str, tuple]] = []
    for n in nodes:
        t = " ".join(n["text"].replace("\n", " ").split(" "))
        marks = tuple((m["type"], (m.get("attrs") or {}).get("href")) for m in
                      _marks_of(list(n.get("marks") or [])))
        if not t:
            continue
        if marks and any(m[0] != "code" for m in marks):
            lead = len(t) - len(t.lstrip())
            trail = len(t) - len(t.rstrip())
            core = t.strip()
            if lead:
                runs.append((t[:lead], ()))
            if core:
                runs.append((core, marks))
            if trail:
                runs.append((t[len(t) - trail:], ()))
        else:
            runs.append((t, marks))

    def opener(m: tuple) -> str:
        return "[" if m[0] == "link" else _DELIM[m[0]]

    def closer(m: tuple) -> str:
        return f"]({_href(m[1] or '')})" if m[0] == "link" else _DELIM[m[0]]
    out: list[str] = []
    open_: list[tuple] = []
    for t, marks in runs:
        code = any(m[0] == "code" for m in marks)
        want = [m for m in marks if m[0] != "code"]
        keep = 0                              # the common prefix stays open
        while keep < len(open_) and keep < len(want) and open_[keep] == want[keep]:
            keep += 1
        out += [closer(m) for m in reversed(open_[keep:])]
        if any(m[0] == "link" for m in want[keep:]) and out and out[-1].endswith("!"):
            out[-1] = out[-1][:-1] + "\\!"          # not an image
        out += [opener(m) for m in want[keep:]]
        open_ = want
        out.append(_code(t) if code else _escape(t))
    out += [closer(m) for m in reversed(open_)]
    text = "".join(out)
    if (m := _LINE_START.match(text)) is not None:
        text = ("\\" + text if not m.group(0)[0].isdigit()
                else re.sub(r"^(\d+)([.)])", r"\1\\\2", text))
    return text


def _cell(nodes: Any) -> Any:
    """A table cell: code can't hold ``|`` there (the table would split it), so such code
    is plain text."""
    if not isinstance(nodes, list):
        return nodes
    return [n | {"marks": [m for m in n.get("marks") or [] if m.get("type") != "code"]}
            if isinstance(n, dict) and "|" in str(n.get("text", "")) else n for n in nodes]


def from_editor(part: Part, value: Any) -> str:
    """Canonical markdown for what the section's editor sent."""
    if not editable(part):
        raise DraftError("not_editable", f"{part.title} is written by the agent: comment to ask "
                                         "for a change.")
    if not isinstance(value, Mapping):
        raise DraftError("invalid", "The editor sent something this section can't hold.")
    if part.fmt == "prose":
        paras = value.get("content") or []
        if value.get("type") != "doc" or not isinstance(paras, list):
            raise DraftError("invalid", "The editor sent something this section can't hold.")
        out = []
        for p in paras:
            if not isinstance(p, Mapping) or p.get("type") != "paragraph":
                raise DraftError("invalid", f"{part.title} is plain paragraphs.")
            md = inline_to_md(p.get("content") or []).strip()
            if md:
                out.append(md)
        return "\n\n".join(out)
    if part.fmt == "choice":
        v = value.get("value")
        if v in (None, ""):
            return ""
        if v not in part.rule["enum"]:
            raise DraftError("invalid", f"{part.title} must be one of: {', '.join(part.rule['enum'])}.")
        return str(v)
    if part.fmt == "list":
        items = value.get("items")
        if not isinstance(items, list):
            raise DraftError("invalid", f"{part.title} is a list.")
        lines = []
        for it in items:
            if not isinstance(it, Mapping):
                raise DraftError("invalid", f"{part.title} is a list.")
            if "item_ref" in part.rule:
                ref = str(it.get("ref") or "")
                if not REF_ITEM.match(ref):
                    raise DraftError("invalid", "Pick the item from the list.")
                note = " ".join(str(it.get("note") or "").split())
                lines.append(f"- {ref}{EM_DASH}{note}" if note else f"- {ref}")
                continue
            text = inline_to_md(it.get("content") or []).strip()
            if not text:
                continue                      # an empty row is dropped
            iid = it.get("id")
            prefix = part.rule.get("item_id")
            if iid and (not prefix or not re.fullmatch(rf"{prefix}-[1-9][0-9]*", str(iid))):
                raise DraftError("invalid", "Item ids are given by the workspace; leave them as they are.")
            lines.append(f"- **{iid}** {text}" if iid else f"- {text}")
        return "\n".join(lines)
    if part.fmt == "table":
        rows = value.get("rows")
        cols = part.rule["columns"]
        if not isinstance(rows, list):
            raise DraftError("invalid", f"{part.title} is a table.")
        body = []
        for r in rows:
            if not isinstance(r, list) or len(r) != len(cols):
                raise DraftError("invalid", f"{part.title} has exactly these columns: "
                                            f"{', '.join(c['name'] for c in cols)}.")
            cells = [inline_to_md(_cell(c)).strip() for c in r]
            if any(cells):
                body.append("| " + " | ".join(cells) + " |")
        if not body:
            return ""
        head = "| " + " | ".join(c["name"] for c in cols) + " |"
        sep = "| " + " | ".join("---" for _ in cols) + " |"
        return "\n".join([head, sep, *body])
    raise DraftError("not_editable", f"{part.title} has no editor.")
