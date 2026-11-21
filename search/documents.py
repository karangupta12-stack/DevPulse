"""
Document builders for each indexed resource type.
Produces the common indexed document schema:
  id, type, workspace_id, project_id, title, content, url, updated_at
"""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from workspaces.models import APIRequest, Document, ProjectFile, Task
from workspaces.api_execution import DISALLOWED_HEADERS, _is_sensitive_header

_CREDENTIAL_PATH_LABEL = re.compile(
    r"^(?:access[-_]?token|api[-_]?key|apikey|auth|authorization|bearer|"
    r"client[-_]?secret|credential|key|password|passwd|secret|session|signature|token)$",
    re.IGNORECASE,
)
_CREDENTIAL_PATH_INLINE = re.compile(
    r"^(?:access[-_]?token|api[-_]?key|apikey|auth|authorization|bearer|"
    r"client[-_]?secret|credential|key|password|passwd|secret|session|signature|token)"
    r"[-_=].+$",
    re.IGNORECASE,
)
_CREDENTIAL_PATH_VALUE = re.compile(
    r"^(?:sk_(?:live|test)_[a-z0-9]{8,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"glpat-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{20,}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|"
    r"[A-Fa-f0-9]{32,}|[A-Za-z0-9_-]{40,})$"
)


def sanitize_api_url(url: str) -> str:
    """Keep useful URL context while removing query values and likely path secrets."""
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        port = parts.port
    except (TypeError, ValueError):
        return ""
    if not hostname or parts.scheme.lower() not in {"http", "https"}:
        return ""

    host = f"[{hostname}]" if ":" in hostname else hostname
    netloc = f"{host}:{port}" if port else host
    safe_segments = []
    redact_next = False
    for segment in parts.path.split("/"):
        if not segment:
            safe_segments.append(segment)
            continue
        decoded = unquote(segment)
        if redact_next:
            safe_segments.append("[REDACTED]")
            redact_next = False
        elif _CREDENTIAL_PATH_LABEL.fullmatch(decoded):
            safe_segments.append(segment)
            redact_next = True
        elif _CREDENTIAL_PATH_INLINE.fullmatch(decoded):
            safe_segments.append("[REDACTED]")
        elif _CREDENTIAL_PATH_VALUE.fullmatch(decoded):
            safe_segments.append("[REDACTED]")
        elif "/" in decoded and _CREDENTIAL_PATH_LABEL.fullmatch(
            decoded.split("/", 1)[0]
        ):
            safe_segments.append("[REDACTED]")
        else:
            safe_segments.append(segment)

    safe_query = urlencode(
        [(key, "[REDACTED]") for key, _ in parse_qsl(parts.query, keep_blank_values=True)]
    )
    return urlunsplit(
        (
            parts.scheme.lower(),
            netloc,
            "/".join(safe_segments),
            safe_query,
            "",
        )
    )


def build_task_document(task: Task) -> dict:
    return {
        "id": f"task__{task.id}",
        "type": "task",
        "workspace_id": str(task.project.workspace_id),
        "project_id": str(task.project_id),
        "title": task.title,
        "content": task.description or "",
        "url": f"/workspaces/{task.project.workspace_id}/projects/{task.project_id}/tasks/{task.id}/",
        "updated_at": task.updated_at.isoformat(),
    }


def build_document_document(doc: Document) -> dict:
    return {
        "id": f"document__{doc.id}",
        "type": "document",
        "workspace_id": str(doc.project.workspace_id),
        "project_id": str(doc.project_id),
        "title": doc.title,
        "content": doc.content or "",
        "url": f"/workspaces/{doc.project.workspace_id}/projects/{doc.project_id}/documents/{doc.id}/",
        "updated_at": doc.updated_at.isoformat(),
    }


def _safe_headers(headers: dict) -> str:
    """Return sanitized header names only — no values, no sensitive keys."""
    if not isinstance(headers, dict):
        return ""
    safe = [
        name for name in headers
        if name.lower() not in DISALLOWED_HEADERS
        and not _is_sensitive_header(name)
        and not name.lower().startswith("x-projectos-")
    ]
    return " ".join(safe)


def build_api_request_document(api_request: APIRequest) -> dict:
    collection = api_request.collection
    project = collection.project
    safe_url = sanitize_api_url(api_request.url)
    content_parts = [
        f"{api_request.method} {safe_url}" if safe_url else api_request.method,
        f"Collection: {collection.name}",
        _safe_headers(api_request.headers or {}),
    ]
    return {
        "id": f"api_request__{api_request.id}",
        "type": "api_request",
        "workspace_id": str(project.workspace_id),
        "project_id": str(project.id),
        "title": f"{api_request.method} {api_request.name}",
        "content": " ".join(p for p in content_parts if p),
        "url": f"/workspaces/{project.workspace_id}/projects/{project.id}/api/collections/{collection.id}/requests/{api_request.id}/",
        "updated_at": api_request.updated_at.isoformat(),
    }


def build_file_document(project_file: ProjectFile) -> dict:
    # Metadata only — never index file bytes, download URLs, Cloudinary public_id
    project = project_file.project
    return {
        "id": f"file__{project_file.id}",
        "type": "file",
        "workspace_id": str(project.workspace_id),
        "project_id": str(project.id),
        "title": project_file.file_name,
        "content": project_file.file_type,
        "url": f"/workspaces/{project.workspace_id}/projects/{project.id}/files/{project_file.id}/",
        "updated_at": project_file.updated_at.isoformat(),
    }


def build_current_document(document_id: str) -> dict | None:
    """Rebuild the current database state rather than applying a stale event payload."""
    try:
        resource_type, object_id = document_id.split("__", 1)
    except (AttributeError, ValueError):
        return None

    models = {
        "task": (Task, "project"),
        "document": (Document, "project"),
        "api_request": (APIRequest, "collection__project"),
        "file": (ProjectFile, "project"),
    }
    model_info = models.get(resource_type)
    builder = BUILDER_MAP.get(resource_type)
    if not model_info or not builder:
        return None
    model, related = model_info
    instance = model.objects.select_related(related).filter(pk=object_id).first()
    return builder(instance) if instance else None


BUILDER_MAP = {
    "task": build_task_document,
    "document": build_document_document,
    "api_request": build_api_request_document,
    "file": build_file_document,
}
