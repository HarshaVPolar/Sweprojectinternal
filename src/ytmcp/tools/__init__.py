"""Tool envelope rendering and dependency definitions."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mcp.types import TextContent

from ytmcp.models import QuotaStatus, ToolResult

if TYPE_CHECKING:
    from ytmcp.services.engagement_service import EngagementService
    from ytmcp.services.playlist_service import PlaylistService
    from ytmcp.services.recommendation_service import RecommendationService
    from ytmcp.services.similarity_service import SimilarityService


@dataclass(frozen=True)
class ToolDeps:
    """Dependencies injected into tool handlers."""

    quota_status: Callable[[], QuotaStatus]
    playlist_service: "PlaylistService | None" = None
    similarity_service: "SimilarityService | None" = None
    recommendation_service: "RecommendationService | None" = None
    engagement_service: "EngagementService | None" = None


def render_result(result: ToolResult) -> list[TextContent]:
    """Render a ToolResult envelope for the installed MCP SDK."""
    return [
        TextContent(type="text", text=result.summary),
        TextContent(type="text", text=result.model_dump_json()),
    ]
