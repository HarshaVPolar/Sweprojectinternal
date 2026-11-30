"""Tool implementation for get_auth_status (B30, SEC-11). Never returns a token value."""

from typing import Any

from mcp.types import ToolAnnotations

from ytmcp.models import QuotaReport, ToolResult
from ytmcp.tools import ToolDeps, render_result

DESCRIPTION = (
    "Report whether this app is authorised with YouTube: has_token, scopes, expiry and whether "
    "the account has a YouTube channel. Never returns a token. Read-only; about 1 quota unit "
    "when a token exists."
)


def register(mcp: Any, deps: ToolDeps) -> None:
    """Register the get_auth_status tool with the MCP server."""
    annotations = ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True
    )

    @mcp.tool(name="get_auth_status", description=DESCRIPTION, annotations=annotations)
    def get_auth_status() -> Any:
        data: dict[str, Any] = (
            deps.auth_status()
            if deps.auth_status is not None
            else {"has_token": False, "scopes": [], "expires_at": None, "channel_present": None}
        )
        summary = (
            f"Authorised with {len(data['scopes'])} scope(s)."
            if data["has_token"]
            else "Not authorised yet; tools that read your account will ask for consent."
        )
        return render_result(
            ToolResult(
                ok=True,
                summary=summary,
                data=data,
                quota=QuotaReport(spent=0, remaining=deps.quota_status().remaining),
            )
        )
