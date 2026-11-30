"""Resource youtube://video/{id}: cached video metadata only; never calls the API (B30)."""

import json
from typing import Any

from ytmcp.domain.sanitiser import sanitise_text, wrap_untrusted
from ytmcp.tools import ToolDeps

TEXT_FIELDS = ("title", "description", "channel_title")


def register(mcp: Any, deps: ToolDeps) -> None:
    @mcp.resource("youtube://video/{id}", mime_type="application/json")
    def video(id: str) -> str:  # noqa: A002 - the URI template names it id
        """Cached normalised metadata of one video."""
        data = deps.cached_video(id) if deps.cached_video is not None else None
        if data is None:
            return json.dumps({"id": id, "message": "This video is not cached; no API call made."})
        out = dict(data)
        for key in TEXT_FIELDS:
            if isinstance(out.get(key), str):
                out[key] = wrap_untrusted(sanitise_text(out[key]))
        out["tags"] = [wrap_untrusted(sanitise_text(t)) for t in out.get("tags", [])]
        return json.dumps(out)
