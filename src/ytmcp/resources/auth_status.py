"""Resource youtube://auth/status: the data of get_auth_status, no token values (B30)."""

import json
from typing import Any

from ytmcp.tools import ToolDeps


def register(mcp: Any, deps: ToolDeps) -> None:
    @mcp.resource("youtube://auth/status", mime_type="application/json")
    def auth_status() -> str:
        """Whether the app is authorised, with scopes and expiry; never a token."""
        if deps.auth_status is None:
            return json.dumps({"has_token": False, "scopes": [], "expires_at": None})
        return json.dumps(deps.auth_status())
