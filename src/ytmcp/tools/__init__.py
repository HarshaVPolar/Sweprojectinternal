"""Tool envelope rendering and dependency definitions."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mcp.types import TextContent

from ytmcp.errors import ErrorCode
from ytmcp.models import ErrorInfo, Proposal, QuotaReport, QuotaStatus, ToolResult

if TYPE_CHECKING:
    from ytmcp.services.engagement_service import EngagementService
    from ytmcp.services.playlist_service import PlaylistService
    from ytmcp.services.recommendation_service import RecommendationService
    from ytmcp.services.similarity_service import SimilarityService


@dataclass(frozen=True)
class ToolDeps:
    """Dependencies injected into tool and resource handlers."""

    quota_status: Callable[[], QuotaStatus]
    playlist_service: "PlaylistService | None" = None
    similarity_service: "SimilarityService | None" = None
    recommendation_service: "RecommendationService | None" = None
    engagement_service: "EngagementService | None" = None
    # B30: auth status as plain data (never a token value), the video cache and stored proposals.
    auth_status: Callable[[], dict[str, Any]] | None = None
    cached_video: Callable[[str], dict[str, Any] | None] | None = None
    load_proposal: Callable[[str], Proposal | None] | None = None


def render_result(result: ToolResult) -> list[TextContent]:
    """Render a ToolResult envelope for the installed MCP SDK."""
    return [
        TextContent(type="text", text=result.summary),
        TextContent(type="text", text=result.model_dump_json()),
    ]


def with_quota(rendered: Any, spent: int, remaining: int) -> Any:
    """Set quota.spent and quota.remaining on a rendered envelope (UI-5); keeps the estimate.

    This is the one place the quota report is built, so no tool computes it by hand.
    """
    if not isinstance(rendered, list) or len(rendered) < 2:
        return rendered
    result = ToolResult.model_validate_json(rendered[1].text)
    quota = QuotaReport(spent=spent, remaining=remaining, estimate=result.quota.estimate)
    return render_result(result.model_copy(update={"quota": quota}))


def rate_limited(remaining: int, message: str, next_step: str) -> list[TextContent]:
    """The RATE_LIMITED error envelope; nothing was spent."""
    return render_result(
        ToolResult(
            ok=False,
            summary=message,
            quota=QuotaReport(spent=0, remaining=remaining),
            error=ErrorInfo(code=ErrorCode.RATE_LIMITED, message=message, next_step=next_step),
        )
    )
