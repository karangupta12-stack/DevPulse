import logging

from django.conf import settings

logger = logging.getLogger(__name__)
_client = None
_search_client = None

INDEX_NAME = "projectos_search"

SEARCHABLE_ATTRIBUTES = ["title", "content", "url"]
FILTERABLE_ATTRIBUTES = ["type", "workspace_id", "project_id"]
SORTABLE_ATTRIBUTES = ["updated_at"]


def reset_client():
    """Reset cached clients (useful for tests and reconfiguration)."""
    global _client, _search_client
    _client = None
    _search_client = None


def _new_client(key):
    url = getattr(settings, "MEILI_URL", "")
    if not getattr(settings, "MEILI_ENABLED", False) or not url or not key:
        return None
    try:
        import meilisearch
        return meilisearch.Client(url, key)
    except Exception as exc:
        logger.warning("Meilisearch client init failed: %s", exc)
        return None


def _get_client():
    """Return the master-key client for indexing and administration."""
    global _client
    if _client is None:
        _client = _new_client(getattr(settings, "MEILI_MASTER_KEY", ""))
    return _client


def get_search_key():
    """Return the explicitly configured search-only key; never fall back to master."""
    key = getattr(settings, "MEILI_SEARCH_KEY", "")
    if not key or key == getattr(settings, "MEILI_MASTER_KEY", ""):
        return None
    return key


def _get_search_client():
    global _search_client
    if _search_client is None:
        _search_client = _new_client(get_search_key())
    return _search_client


def get_index():
    """Return the administrative Meilisearch index object or None."""
    client = _get_client()
    if not client:
        return None
    try:
        return client.index(INDEX_NAME)
    except Exception as exc:
        logger.warning("Failed to get Meilisearch index: %s", exc)
        return None


def configure_index():
    """Idempotent index configuration."""
    client = _get_client()
    if not client:
        return False
    try:
        try:
            client.get_index(INDEX_NAME)
        except Exception:
            _wait_for_task(
                client,
                client.create_index(INDEX_NAME, {"primaryKey": "id"}),
            )

        index = client.index(INDEX_NAME)
        _wait_for_task(client, index.update_searchable_attributes(SEARCHABLE_ATTRIBUTES))
        _wait_for_task(client, index.update_filterable_attributes(FILTERABLE_ATTRIBUTES))
        _wait_for_task(client, index.update_sortable_attributes(SORTABLE_ATTRIBUTES))
        return True
    except Exception as exc:
        logger.warning("Meilisearch index configuration failed: %s", exc)
        return False


def _wait_for_task(client, task_info):
    task_uid = getattr(task_info, "task_uid", getattr(task_info, "uid", None))
    if task_uid is None:
        raise RuntimeError("Meilisearch did not return a task identifier")
    task = client.wait_for_task(task_uid, timeout_in_ms=30000)
    if getattr(task, "status", None) != "succeeded":
        error = getattr(task, "error", None)
        code = error.get("code") if isinstance(error, dict) else None
        message = f"Meilisearch task {task_uid} finished with status {getattr(task, 'status', 'unknown')}"
        if code:
            message += f" ({code})"
        raise RuntimeError(message)
    return task


def wait_for_task(task_info):
    """Wait for an administrative Meilisearch task to complete successfully."""
    client = _get_client()
    if not client:
        raise RuntimeError("Meilisearch administrative client is unavailable")
    return _wait_for_task(client, task_info)


def upsert_document(document: dict) -> bool:
    """Upsert a single document and wait for Meilisearch to confirm indexing."""
    client = _get_client()
    index = get_index()
    if not client or not index:
        raise RuntimeError("Meilisearch index is unavailable")
    try:
        _wait_for_task(client, index.add_documents([document]))
        return True
    except Exception as exc:
        logger.warning("Meilisearch upsert failed for %s: %s", document.get("id"), exc)
        raise


def delete_document(document_id: str) -> bool:
    """Delete a document and wait for Meilisearch to confirm deletion."""
    client = _get_client()
    index = get_index()
    if not client or not index:
        raise RuntimeError("Meilisearch index is unavailable")
    try:
        _wait_for_task(client, index.delete_document(document_id))
        return True
    except Exception as exc:
        logger.warning("Meilisearch delete failed for %s: %s", document_id, exc)
        raise


def search_documents(query: str, filters: str = "", limit: int = 20, offset: int = 0) -> dict:
    """Execute a Meilisearch search with the restricted search-only key."""
    client = _get_search_client()
    index = client.index(INDEX_NAME) if client else None
    if not index:
        raise RuntimeError("Meilisearch search client is unavailable")
    params = {
        "limit": limit,
        "offset": offset,
        "attributesToRetrieve": ["id", "type", "title", "content", "url", "updated_at"],
        "attributesToHighlight": ["title", "content"],
        "highlightPreTag": "",
        "highlightPostTag": "",
    }
    if filters:
        params["filter"] = filters
    return index.search(query, params)


def is_available() -> bool:
    """Check availability using the restricted query client."""
    client = _get_search_client()
    if not client:
        return False
    try:
        client.health()
        return True
    except Exception:
        return False
