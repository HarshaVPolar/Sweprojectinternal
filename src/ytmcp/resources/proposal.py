"""Resource youtube://playlist/proposal/{id}: state, expiry, items; no approval data (B30)."""

import json
from typing import Any

from ytmcp.domain.sanitiser import sanitise_text, wrap_untrusted
from ytmcp.tools import ToolDeps


def _untrusted(text: str) -> str:
    return wrap_untrusted(sanitise_text(text))


def register(mcp: Any, deps: ToolDeps) -> None:
    @mcp.resource("youtube://playlist/proposal/{id}", mime_type="application/json")
    def proposal(id: str) -> str:  # noqa: A002 - the URI template names it id
        """A stored playlist proposal: state, expiry, items and totals."""
        p = deps.load_proposal(id) if deps.load_proposal is not None else None
        if p is None:
            return json.dumps({"proposal_id": id, "message": "Unknown proposal."})
        return json.dumps(
            {
                "proposal_id": p.proposal_id,
                "state": p.state.value if hasattr(p.state, "value") else str(p.state),
                "expires_at": p.expires_at.isoformat(),
                "feasible": p.feasible,
                "total_s": p.total_s,
                "estimated_cost": p.estimated_cost,
                "items": [
                    {
                        "position": i.position,
                        "video_id": i.video_id,
                        "title": _untrusted(i.title),
                        "channel": _untrusted(i.channel_title),
                        "duration_s": i.duration_s,
                    }
                    for i in p.items
                ],
            }
        )
