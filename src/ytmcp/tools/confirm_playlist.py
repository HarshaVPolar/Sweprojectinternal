"""Tool implementation for confirm_playlist (B25, FR-5.9 to FR-5.14, SEC-5)."""

from typing import Any

from mcp.types import ToolAnnotations

try:
    from mcp.server.mcpserver import Context
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import Context  # type: ignore[attr-defined,no-redef]
from pydantic import BaseModel, Field

from ytmcp.errors import ErrorCode, YtmcpError
from ytmcp.models import ConfirmResult, ErrorInfo, ProposalState, QuotaReport, ToolResult
from ytmcp.tools import ToolDeps, render_result

DESCRIPTION = (
    "Create the YouTube playlist of a stored proposal, or resume a partially created one. "
    "Call this only after the user explicitly confirmed the proposal in this conversation. "
    "A human approval outside the conversation is also required: if the result is "
    "APPROVAL_PENDING, tell the user to approve in the window that opened, then call this "
    "tool again. Costs 1 + 50 + 50 per video (resume: 1 + 50 per missing video)."
)


class ApprovalSchema(BaseModel):
    approve: bool = Field(title="Approve")


class SdkApprovalContext:
    """Adapts the installed MCP SDK context to the gate's ApprovalContext protocol."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx

    def supports_elicitation(self) -> bool:
        try:
            caps = self._ctx.client_capabilities
        except Exception:
            return False
        return caps is not None and getattr(caps, "elicitation", None) is not None

    async def elicit(self, message: str) -> str:
        result = await self._ctx.elicit(message=message, schema=ApprovalSchema)
        if result.action == "accept":
            data = result.data
            return "accept" if isinstance(data, ApprovalSchema) and data.approve else "decline"
        return "decline" if result.action == "decline" else "cancel"


def _quota(deps: ToolDeps) -> QuotaReport:
    return QuotaReport(spent=0, remaining=deps.quota_status().remaining)


def _error(deps: ToolDeps, code: str, message: str, next_step: str, **extra: Any) -> Any:
    return render_result(
        ToolResult(
            ok=False,
            summary=message,
            quota=_quota(deps),
            error=ErrorInfo(code=code, message=message, next_step=next_step),
            **extra,
        )
    )


def _data(result: ConfirmResult) -> dict[str, Any]:
    return {
        "state": result.state.value,
        "playlist_url": result.playlist_url,
        "items_added": result.items_added,
        "items_missing": result.items_missing,
    }


def register(mcp: Any, deps: ToolDeps) -> None:
    """Register the confirm_playlist tool with the MCP server."""
    annotations = ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    )

    @mcp.tool(name="confirm_playlist", description=DESCRIPTION, annotations=annotations)
    async def confirm_playlist(proposal_id: str, ctx: Context) -> Any:  # type: ignore[type-arg]
        service = deps.playlist_service
        if service is None:
            return _error(deps, ErrorCode.UPSTREAM_ERROR, "Playlist service unavailable.", "")
        try:
            result = await service.confirm(proposal_id, SdkApprovalContext(ctx))
        except YtmcpError as err:
            return _error(deps, err.code, err.message, err.next_step)

        if result.state is ProposalState.PARTIALLY_CREATED:
            return _error(
                deps,
                ErrorCode.UPSTREAM_ERROR,
                f"The playlist was only partly created ({result.items_added} of "
                f"{result.items_added + result.items_missing} videos).",
                "Call confirm_playlist again with the same proposal_id to resume.",
                data=_data(result),
                notices=result.notices,
            )
        return render_result(
            ToolResult(
                ok=True,
                summary=f"Created the playlist with {result.items_added} videos.",
                data=_data(result),
                quota=_quota(deps),
                notices=result.notices,
            )
        )
