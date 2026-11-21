"""
Authorization helpers for search result validation.
Enforces real-time PostgreSQL permissions over candidate search results
(preventing data leakage from stale Meilisearch indices).
"""
from workspaces.models import WorkspaceMembership


def get_authorized_workspace_ids(user) -> list:
    """Return all workspace IDs the user is currently an active member of."""
    if not user or not user.is_authenticated:
        return []
    return list(
        WorkspaceMembership.objects.filter(user=user).values_list("workspace_id", flat=True)
    )


def get_authorized_project_ids(user, workspace_ids=None) -> list:
    """Return all project IDs accessible to the user."""
    from workspaces.models import Project

    member_ws = workspace_ids if workspace_ids is not None else get_authorized_workspace_ids(user)
    # Re-validate that user is actually a member of these workspace_ids
    valid_ws = list(
        WorkspaceMembership.objects.filter(
            user=user, workspace_id__in=member_ws
        ).values_list("workspace_id", flat=True)
    )
    return list(Project.objects.filter(workspace_id__in=valid_ws).values_list("id", flat=True))


def filter_authorized_result_ids(user, candidate_ids: list, workspace_ids: list) -> set:
    """
    Given candidate document IDs (namespaced e.g. "task__uuid"), return the
    subset that the user is currently authorized to access.
    Validates against current DB state — handles stale index data and revoked memberships.
    """
    if not candidate_ids or not workspace_ids or not user.is_authenticated:
        return set()

    from workspaces.models import APIRequest, Document, ProjectFile, Task

    authorized = set()
    project_ids = get_authorized_project_ids(user, workspace_ids)
    project_id_set = set(project_ids)

    # Group by type
    tasks, documents, api_requests, files = [], [], [], []
    for doc_id in candidate_ids:
        if not isinstance(doc_id, str):
            continue
        if doc_id.startswith("task__"):
            tasks.append(doc_id[6:])
        elif doc_id.startswith("document__"):
            documents.append(doc_id[10:])
        elif doc_id.startswith("api_request__"):
            api_requests.append(doc_id[13:])
        elif doc_id.startswith("file__"):
            files.append(doc_id[6:])

    if tasks:
        valid = Task.objects.filter(
            id__in=tasks, project_id__in=project_id_set
        ).values_list("id", flat=True)
        for tid in valid:
            authorized.add(f"task__{tid}")

    if documents:
        valid = Document.objects.filter(
            id__in=documents, project_id__in=project_id_set
        ).values_list("id", flat=True)
        for did in valid:
            authorized.add(f"document__{did}")

    if api_requests:
        valid = APIRequest.objects.filter(
            id__in=api_requests, collection__project_id__in=project_id_set
        ).values_list("id", flat=True)
        for rid in valid:
            authorized.add(f"api_request__{rid}")

    if files:
        valid = ProjectFile.objects.filter(
            id__in=files, project_id__in=project_id_set
        ).values_list("id", flat=True)
        for fid in valid:
            authorized.add(f"file__{fid}")

    return authorized
