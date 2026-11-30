"""Resource youtube://quota/status: the data of get_quota_status (B30)."""

import json
from typing import Any

from ytmcp.tools import ToolDeps


def register(mcp: Any, deps: ToolDeps) -> None:
    @mcp.resource("youtube://quota/status", mime_type="application/json")
    def quota_status() -> str:
        """Today's quota use and what remains."""
        return json.dumps(deps.quota_status().model_dump(mode="json"))
