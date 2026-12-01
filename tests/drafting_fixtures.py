"""Shared by the drafting tests: Legion's schemas with the drafting rule files from the spec's
examples on top, and the worked example documents."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from legion_orch.store import SchemaRegistry

ROOT = Path(__file__).resolve().parent.parent
EX = ROOT / "docs" / "drafting-workspace" / "examples"
ASSETS = SchemaRegistry(ROOT / "assets" / "schemas")


def registry() -> SchemaRegistry:
    """Legion's schemas with the drafting ones from the spec's examples on top: the stricter
    ``requirements`` and ``delta-spec`` replace the loose ones, as M4 will ship them. (Legion's
    asset check refuses schema files nothing references, so they stay out of ``assets/`` until
    M4 binds them.)"""
    with tempfile.TemporaryDirectory() as d:
        shutil.copytree(ROOT / "assets" / "schemas", d, dirs_exist_ok=True)
        for f in (EX / "schemas").glob("*.json"):
            shutil.copy(f, d)
        return SchemaRegistry(Path(d))


REG = registry()
INTENT = (EX / "intent.example.md").read_text()
REQS = (EX / "requirements.example.md").read_text()
REQ1 = (EX / "specs" / "REQ-1.example.md").read_text()
