"""explorer: publishes the intent drafted with the requester (docs/drafting-workspace 03 § 5).

Its publish run copies the files ``publish_render`` rendered from the drafts into the document
store. The publish-render guard (G-PR1) checks that every rendered file was attested with
exactly the rendered content, so the requester signs what they finalised."""
from __future__ import annotations

from ..attest import FILE_RE
from ..view import RoleContext
from .base import Report, RoleHandler, register


def attested(e: RoleContext, r: Report) -> dict[str, str]:
    """Paths (relative to the change) of the report's attested documents -> their sha256."""
    prefix = e.p("")
    out = {}
    for a in [str(x) for x in r.parsed] + [str(v) for v in r.outputs.values() if isinstance(v, str)]:
        m = FILE_RE.match(a)
        if m and m["path"].startswith(prefix):
            out[m["path"][len(prefix):]] = e.docs.read(m["path"], int(m["version"])).sha256
    return out


class Drafted(RoleHandler):
    """A drafting role's publish run: G-PR1."""

    async def guards(self, e: RoleContext, r: Report) -> list[str]:
        if e.drafting is None or not r.ticket.drafting:
            return []
        return e.drafting.render_problems(e.cid, r.ticket, attested(e, r))


@register
class Explorer(Drafted):
    roles = ("explorer",)
