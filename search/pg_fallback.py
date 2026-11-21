"""
PostgreSQL fallback search when Meilisearch is unavailable.
Applies identical authorization rules to the main search endpoint.
Limited: prefix/substring match only, no typo tolerance.
"""
import logging
from django.db.models import Q

from workspaces.models import (
    APIRequest, Document, ProjectFile, Task, WorkspaceMembership,
)
from .documents import sanitize_api_url

logger = logging.getLogger(__name__)

MAX_PG_RESULTS = 50  # never fetch unbounded


def _authorized_project_ids(user, workspace_ids):
    """Return project IDs accessible to user within the given workspace IDs."""
    from workspaces.models import Project
    valid_ws_ids = list(
        WorkspaceMembership.objects.filter(
            user=user, workspace_id__in=workspace_ids
        ).values_list("workspace_id", flat=True)
    )
    return list(
        Project.objects.filter(workspace_id__in=valid_ws_ids).values_list("id", flat=True)
    )


def pg_search(user, query: str, resource_types: list, workspace_ids: list, limit: int = 20, offset: int = 0) -> dict:
    """
    Execute PostgreSQL fallback search.
    Returns {"results": [...], "total": int, "degraded": True}
    """
    if not query or not workspace_ids:
        return {"results": [], "total": 0, "degraded": True}

    q = query[:200]
    project_ids = _authorized_project_ids(user, workspace_ids)
    results = []

    if "task" in resource_types:
        tasks = Task.objects.filter(
            project_id__in=project_ids,
        ).filter(
            Q(title__icontains=q) | Q(description__icontains=q)
        ).select_related("project").order_by("-updated_at")[:MAX_PG_RESULTS]

        for task in tasks:
            snippet = task.description[:200] if task.description else task.title[:200]
            results.append({
                "id": f"task__{task.id}",
                "type": "task",
                "title": task.title,
                "snippet": snippet,
                "url": f"/workspaces/{task.project.workspace_id}/projects/{task.project_id}/tasks/{task.id}/",
                "updated_at": task.updated_at.isoformat(),
            })

    if "document" in resource_types:
        docs = Document.objects.filter(
            project_id__in=project_ids,
        ).filter(
            Q(title__icontains=q) | Q(content__icontains=q)
        ).select_related("project").order_by("-updated_at")[:MAX_PG_RESULTS]

        for doc in docs:
            snippet = doc.content[:200] if doc.content else doc.title[:200]
            results.append({
                "id": f"document__{doc.id}",
                "type": "document",
                "title": doc.title,
                "snippet": snippet,
                "url": f"/workspaces/{doc.project.workspace_id}/projects/{doc.project_id}/documents/{doc.id}/",
                "updated_at": doc.updated_at.isoformat(),
            })

    if "api_request" in resource_types:
        reqs = APIRequest.objects.filter(
            collection__project_id__in=project_ids,
        ).filter(
            Q(name__icontains=q) | Q(url__icontains=q)
        ).select_related("collection__project").order_by("-updated_at")[:MAX_PG_RESULTS]

        for req in reqs:
            project = req.collection.project
            results.append({
                "id": f"api_request__{req.id}",
                "type": "api_request",
                "title": f"{req.method} {req.name}",
                "snippet": sanitize_api_url(req.url)[:200],
                "url": f"/workspaces/{project.workspace_id}/projects/{project.id}/api/collections/{req.collection_id}/requests/{req.id}/",
                "updated_at": req.updated_at.isoformat(),
            })

    if "file" in resource_types:
        files = ProjectFile.objects.filter(
            project_id__in=project_ids,
        ).filter(
            Q(file_name__icontains=q) | Q(file_type__icontains=q)
        ).select_related("project").order_by("-updated_at")[:MAX_PG_RESULTS]

        for f in files:
            results.append({
                "id": f"file__{f.id}",
                "type": "file",
                "title": f.file_name,
                "snippet": f.file_type,
                "url": f"/workspaces/{f.project.workspace_id}/projects/{f.project_id}/files/{f.id}/",
                "updated_at": f.updated_at.isoformat(),
            })

    # Sort all results by updated_at descending
    results.sort(key=lambda r: r["updated_at"], reverse=True)
    total = len(results)
    paged = results[offset:offset + limit]

    return {"results": paged, "total": total, "degraded": True}


def pg_search_count(user, query: str, resource_types: list, workspace_ids: list) -> int:
    """Count only current, authorized database records matching the query."""
    if not query or not workspace_ids:
        return 0

    q = query[:200]
    project_ids = _authorized_project_ids(user, workspace_ids)
    total = 0

    if "task" in resource_types:
        total += Task.objects.filter(project_id__in=project_ids).filter(
            Q(title__icontains=q) | Q(description__icontains=q)
        ).count()

    if "document" in resource_types:
        total += Document.objects.filter(project_id__in=project_ids).filter(
            Q(title__icontains=q) | Q(content__icontains=q)
        ).count()

    if "api_request" in resource_types:
        total += APIRequest.objects.filter(
            collection__project_id__in=project_ids
        ).filter(
            Q(name__icontains=q) | Q(url__icontains=q)
        ).count()

    if "file" in resource_types:
        total += ProjectFile.objects.filter(project_id__in=project_ids).filter(
            Q(file_name__icontains=q) | Q(file_type__icontains=q)
        ).count()

    return total
