"""Document schemas and path bindings (``assets/schemas/``).

* ``bindings.yaml`` – ordered list of ``{pattern, schema}``; patterns are relative to a change
  (``changes/<id>/`` is stripped first) and use ``fnmatch`` syntax. First match wins; the last
  binding should be a catch-all so every document has a schema.
* ``<name>.json`` – either a JSON Schema (draft 2020-12) for JSON documents, or a rule document
  with ``"x-format": "markdown"`` (``required_headings``, ``required_patterns``; or the structured
  ``sections`` / ``repeat`` / ``completeness`` format of :mod:`.mdrules`) or ``"x-format": "text"``
  for free text.

The document store calls :meth:`SchemaRegistry.check` on every write and records the schema name
and sha with the version.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

from .mdrules import COMPLETE, Issue, MarkdownRules, Resolver, RuleError, is_structured

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
CHANGE_PREFIX = re.compile(r"^changes/[^/]+/")
MAX_ERRORS = 8


class SchemaError(Exception):
    """Invalid schema definitions (raised at load) or invalid content (raised at write)."""


@dataclass
class Schema:
    name: str
    body: dict
    sha: str
    fmt: str  # json | markdown | text
    validator: Draft202012Validator | None = None
    rules: MarkdownRules | None = None   # structured markdown (sections / repeat)


class SchemaRegistry:
    def __init__(self, root: Path):
        self.root = Path(root)
        if not (self.root / "bindings.yaml").is_file():
            raise SchemaError(f"{self.root}/bindings.yaml not found")
        self.schemas: dict[str, Schema] = {}
        for p in sorted(self.root.glob("*.json")):
            if not NAME_RE.match(p.stem):
                raise SchemaError(f"{p}: schema files must be named <lowercase-name>.json")
            raw = p.read_bytes()
            try:
                body = json.loads(raw)
            except json.JSONDecodeError as e:
                raise SchemaError(f"{p}: not valid JSON: {e}") from None
            fmt = body.get("x-format", "json")
            if fmt not in ("json", "markdown", "text"):
                raise SchemaError(f"{p}: x-format must be json, markdown or text")
            validator = rules = None
            if fmt == "markdown" and is_structured(body):
                try:
                    rules = MarkdownRules(p.stem, body)
                except RuleError as e:
                    raise SchemaError(f"{p}: {e}") from None
            if fmt == "json":
                Draft202012Validator.check_schema(body)
                validator = Draft202012Validator(body)
            else:
                for rx in body.get("required_patterns", []):
                    re.compile(rx)
            self.schemas[p.stem] = Schema(p.stem, body, "sha256:" + hashlib.sha256(raw).hexdigest(),
                                          fmt, validator, rules)
        self.bindings: list[tuple[str, str]] = []
        for b in yaml.safe_load((self.root / "bindings.yaml").read_text()) or []:
            if set(b) != {"pattern", "schema"}:
                raise SchemaError(f"bindings.yaml: each entry needs exactly pattern and schema: {b}")
            if b["schema"] not in self.schemas:
                raise SchemaError(f"bindings.yaml: unknown schema {b['schema']!r}")
            self.bindings.append((b["pattern"], b["schema"]))

    # ------------------------------------------------------------------ lookup
    def bound(self, path: str) -> str:
        rel = CHANGE_PREFIX.sub("", path)
        for pattern, name in self.bindings:
            if fnmatch.fnmatchcase(rel, pattern):
                return name
        raise SchemaError(f"G-W3: no schema is bound to {path}")

    def get(self, name: str) -> Schema:
        try:
            return self.schemas[name]
        except KeyError:
            raise SchemaError(f"unknown schema {name!r}") from None

    # ------------------------------------------------------------------ validation
    def issues(self, name: str, content: str, *, level: str = COMPLETE,
               sections=None, resolver: Resolver | None = None, retired=()) -> list[Issue]:
        """Structured issues for a structured markdown schema (see :meth:`.MarkdownRules.validate`);
        other schemas report their messages as ``invalid`` issues."""
        s = self.get(name)
        if s.rules is None:
            return [Issue("invalid", "format_mismatch", m) for m in self.validate(name, content)]
        out = s.rules.validate(content, level=level, sections=sections, resolver=resolver,
                               retired=retired)
        return out + [Issue("invalid", "format_mismatch", m) for m in self._legacy(s, content)]

    def validate(self, name: str, content: str, *, resolver: Resolver | None = None) -> list[str]:
        s = self.get(name)
        if s.fmt == "text":
            return []
        if s.rules is not None:
            if resolver is None and s.rules.cross_document:
                return [f"schema {name!r} checks references to other documents, and none were given"]
            return [i.message if i.section is None else f"{i.section}: {i.message}"
                    for i in self.issues(name, content, resolver=resolver)][:MAX_ERRORS]
        if s.fmt == "markdown":
            return self._legacy(s, content)
        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            return [f"not valid JSON: {e}"]
        return self.validate_data(name, data)

    @staticmethod
    def _legacy(s: Schema, content: str) -> list[str]:
        """``required_headings`` and ``required_patterns`` (markdown rule files)."""
        errs = []
        headings = {m.group(1).strip().lower()
                    for m in re.finditer(r"^#{1,6}\s+(.+?)\s*#*\s*$", content, re.M)}
        for h in s.body.get("required_headings", []):
            if h.lower() not in headings:
                errs.append(f"missing heading '{h}'")
        patterns = s.body.get("required_patterns", [])
        descriptions = s.body.get("pattern_descriptions", [])
        descriptions = (descriptions + [None] * len(patterns))[:len(patterns)]
        for rx, why in zip(patterns, descriptions, strict=True):
            if not re.search(rx, content, re.M):
                errs.append(f"must contain {why or 'a match for /' + rx + '/'}")
        return errs

    def validate_data(self, name: str, data) -> list[str]:
        s = self.get(name)
        errs = sorted(s.validator.iter_errors(data), key=lambda e: list(e.absolute_path))
        out = []
        for e in errs[:MAX_ERRORS]:
            where = "/".join(str(x) for x in e.absolute_path) or "(root)"
            out.append(f"{where}: {e.message}")
        if len(errs) > MAX_ERRORS:
            out.append(f"... and {len(errs) - MAX_ERRORS} more")
        return out

    def check(self, path: str, content: str, schema: str | None = None,
              resolver: Resolver | None = None) -> Schema:
        """Guard G-W3: resolve the bound schema, refuse a mismatched name, validate content.
        A published document is always finished: structured schemas are checked valid *and*
        complete, every reference against ``resolver`` (the change's signed documents)."""
        name = self.bound(path)
        if schema is not None and schema != name:
            raise SchemaError(f"G-W3: {path} is bound to schema {name!r}, not {schema!r}")
        errs = self.validate(name, content, resolver=resolver)
        if errs:
            raise SchemaError(f"G-W3: {path} does not match schema {name!r}: " + "; ".join(errs))
        return self.schemas[name]
