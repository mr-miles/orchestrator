"""Immutable, versioned, schema-validated document store and its MCP tools.

Self-contained: nothing here imports the orchestrator. The orchestrator plugs in a per-caller
:class:`~legion_orch.store.mcp.StoreSession` (namespace, read filter, write policy).
"""
from .docstore import (
    DocCheck,
    DocMeta,
    DocStore,
    DocStoreError,
    DocVersion,
    SchemaViolation,
    VersionConflict,
    now_iso,
)
from .mdrules import Issue, LayeredResolver, MapResolver, Resolved, SignedResolver
from .schemas import Schema, SchemaError, SchemaRegistry

__all__ = ["DocCheck", "DocMeta", "DocStore", "DocStoreError", "DocVersion", "SchemaViolation",
           "VersionConflict", "now_iso", "Schema", "SchemaError", "SchemaRegistry",
           "Issue", "LayeredResolver", "MapResolver", "Resolved", "SignedResolver"]
