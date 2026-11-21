import logging
import re
import uuid

from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .client import is_available, search_documents
from .permissions import (
    filter_authorized_result_ids,
    get_authorized_workspace_ids,
)
from .documents import sanitize_api_url
from .pg_fallback import pg_search, pg_search_count

logger = logging.getLogger(__name__)

ALLOWED_TYPES = {"task", "document", "api_request", "file"}
MAX_QUERY_LENGTH = 300
MAX_PAGE_SIZE = 50
DEFAULT_PAGE_SIZE = 10


def _get_snippet(hit: dict) -> str:
    """Extract snippet from highlighted content or plain content."""
    formatted = hit.get("_formatted") or {}
    content = formatted.get("content") or hit.get("content") or ""
    title = formatted.get("title") or hit.get("title") or ""
    text = content if content else title
    if hit.get("type") == "api_request" or str(hit.get("id", "")).startswith(
        "api_request__"
    ):
        text = re.sub(
            r"https?://[^\s<>\"']+",
            lambda match: sanitize_api_url(match.group(0)),
            text,
            flags=re.IGNORECASE,
        )
    return text[:300]


class SearchView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        q = request.query_params.get("q", "").strip()
        if not q:
            return Response(
                {"detail": "Search query 'q' parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(q) > MAX_QUERY_LENGTH:
            return Response(
                {"detail": f"Search query exceeds maximum length of {MAX_QUERY_LENGTH} characters."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Type filter
        type_param = request.query_params.get("type", "").strip().lower()
        if type_param:
            if type_param not in ALLOWED_TYPES:
                return Response(
                    {"detail": f"Invalid resource type '{type_param}'. Allowed types: {', '.join(sorted(ALLOWED_TYPES))}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            resource_types = [type_param]
        else:
            resource_types = sorted(list(ALLOWED_TYPES))

        # Pagination validation
        page_raw = request.query_params.get("page", 1)
        page_size_raw = request.query_params.get("page_size", DEFAULT_PAGE_SIZE)
        try:
            page = int(page_raw)
            page_size = int(page_size_raw)
            if page < 1 or page_size < 1:
                raise ValueError("Page and page_size must be positive integers.")
            page_size = min(page_size, MAX_PAGE_SIZE)
        except (ValueError, TypeError):
            return Response(
                {"detail": "Invalid pagination parameters."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        offset = (page - 1) * page_size
        limit = page_size

        # Server-authoritative workspace membership (never trust client)
        authorized_workspace_ids = get_authorized_workspace_ids(request.user)
        if not authorized_workspace_ids:
            return Response({
                "results": [],
                "total": 0,
                "page": page,
                "page_size": page_size,
                "degraded": False,
            })

        # Optional client workspace_id filter
        client_ws = request.query_params.get("workspace_id", "").strip()
        if client_ws:
            try:
                parsed_ws_id = uuid.UUID(client_ws)
            except (ValueError, AttributeError):
                return Response(
                    {"detail": "Invalid workspace_id parameter."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if parsed_ws_id not in authorized_workspace_ids:
                # Silently return empty results — no information leakage
                return Response({
                    "results": [],
                    "total": 0,
                    "page": page,
                    "page_size": page_size,
                    "degraded": False,
                })
            search_workspace_ids = [parsed_ws_id]
        else:
            search_workspace_ids = authorized_workspace_ids

        # Try Meilisearch first if available
        if is_available():
            try:
                return self._meili_search(
                    request, q, resource_types, search_workspace_ids,
                    page, page_size, limit, offset, authorized_workspace_ids
                )
            except Exception as exc:
                logger.warning("Meilisearch search failed, falling back to PostgreSQL: %s", exc)

        # PostgreSQL fallback
        try:
            pg_result = pg_search(
                user=request.user,
                query=q,
                resource_types=resource_types,
                workspace_ids=search_workspace_ids,
                limit=limit,
                offset=offset,
            )
            return Response({
                **pg_result,
                "page": page,
                "page_size": page_size,
                "notice": "Limited search: full-text index unavailable. Results may be incomplete.",
            })
        except Exception as exc:
            logger.error("PostgreSQL fallback search failed: %s", exc)
            return Response(
                {"detail": "Search service is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

    def _meili_search(
        self, request, q, resource_types, search_workspace_ids,
        page, page_size, limit, offset, authorized_workspace_ids
    ):
        # Build Meilisearch filters
        type_filter = " OR ".join(f'type = "{t}"' for t in resource_types)
        ws_filter = " OR ".join(f'workspace_id = "{str(w)}"' for w in search_workspace_ids)
        filters = f"({type_filter}) AND ({ws_filter})"

        raw = search_documents(q, filters=filters, limit=limit, offset=offset)
        hits = raw.get("hits", [])
        total = pg_search_count(
            request.user,
            q,
            resource_types,
            search_workspace_ids,
        )

        # Validate candidate IDs against current DB state (handles stale index data)
        candidate_ids = [h["id"] for h in hits if "id" in h]
        authorized_ids = filter_authorized_result_ids(
            request.user, candidate_ids, search_workspace_ids
        )

        results = []
        for hit in hits:
            doc_id = hit.get("id")
            if doc_id not in authorized_ids:
                continue
            results.append({
                "id": doc_id,
                "type": hit.get("type"),
                "title": hit.get("title", ""),
                "snippet": _get_snippet(hit),
                "url": hit.get("url", ""),
                "updated_at": hit.get("updated_at"),
            })

        return Response({
            "results": results,
            "total": total,
            "page": page,
            "page_size": page_size,
            "degraded": False,
        })
