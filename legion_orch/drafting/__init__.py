"""The drafting workspace (docs/drafting-workspace): drafts a person and an agent write together
before Finalise publishes them into the document store."""
from .model import Actor, DraftError
from .store import DraftResolver, DraftStore

__all__ = ["Actor", "DraftError", "DraftResolver", "DraftStore"]
