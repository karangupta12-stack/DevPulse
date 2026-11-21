"""
Helpers to write to the search outbox inside business transactions.
Call enqueue_upsert / enqueue_delete inside the same atomic block
as the business save. Never call after the transaction has committed.
"""
import logging
from django.db import transaction

from .documents import (
    build_task_document,
    build_document_document,
    build_api_request_document,
    build_file_document,
)
from .models import SearchOutboxEvent

logger = logging.getLogger(__name__)


def _dispatch_event(event_id):
    try:
        from .tasks import process_outbox_event
        process_outbox_event.delay(str(event_id))
    except Exception as exc:
        logger.warning(
            "Failed to dispatch Celery task for outbox event %s: %s",
            event_id,
            exc,
        )


def _dispatch_pending():
    try:
        from .tasks import dispatch_pending_outbox
        dispatch_pending_outbox.delay()
    except Exception as exc:
        logger.warning("Failed to dispatch pending search outbox scan: %s", exc)


def _enqueue(event_type: str, document_id: str, payload=None):
    event = SearchOutboxEvent.objects.create(
        event_type=event_type,
        document_id=document_id,
        payload=payload,
    )
    transaction.on_commit(lambda: _dispatch_event(event.id))
    return event


def enqueue_delete_events(document_ids, *, batch_size=500):
    """Create cascade-delete events in bounded batches within the caller's transaction."""
    count = 0
    batch = []
    for document_id in document_ids:
        batch.append(
            SearchOutboxEvent(
                event_type=SearchOutboxEvent.EventType.DELETE,
                document_id=document_id,
            )
        )
        if len(batch) >= batch_size:
            SearchOutboxEvent.objects.bulk_create(batch, batch_size=batch_size)
            count += len(batch)
            batch = []
    if batch:
        SearchOutboxEvent.objects.bulk_create(batch, batch_size=batch_size)
        count += len(batch)
    if count:
        transaction.on_commit(_dispatch_pending)
    return count


def enqueue_upsert_documents(documents, *, batch_size=500):
    """Create bulk upsert events in bounded batches within the caller's transaction."""
    count = 0
    batch = []
    for document in documents:
        batch.append(
            SearchOutboxEvent(
                event_type=SearchOutboxEvent.EventType.UPSERT,
                document_id=document["id"],
                payload=document,
            )
        )
        if len(batch) >= batch_size:
            SearchOutboxEvent.objects.bulk_create(batch, batch_size=batch_size)
            count += len(batch)
            batch = []
    if batch:
        SearchOutboxEvent.objects.bulk_create(batch, batch_size=batch_size)
        count += len(batch)
    if count:
        transaction.on_commit(_dispatch_pending)
    return count


def enqueue_task_upsert(task):
    doc = build_task_document(task)
    return _enqueue(SearchOutboxEvent.EventType.UPSERT, doc["id"], doc)


def enqueue_task_delete(task_id, project_workspace_id=None):
    return _enqueue(SearchOutboxEvent.EventType.DELETE, f"task__{task_id}")


def enqueue_document_upsert(document):
    doc = build_document_document(document)
    return _enqueue(SearchOutboxEvent.EventType.UPSERT, doc["id"], doc)


def enqueue_document_delete(document_id):
    return _enqueue(SearchOutboxEvent.EventType.DELETE, f"document__{document_id}")


def enqueue_api_request_upsert(api_request):
    doc = build_api_request_document(api_request)
    return _enqueue(SearchOutboxEvent.EventType.UPSERT, doc["id"], doc)


def enqueue_api_request_delete(api_request_id):
    return _enqueue(SearchOutboxEvent.EventType.DELETE, f"api_request__{api_request_id}")


def enqueue_file_upsert(project_file):
    doc = build_file_document(project_file)
    return _enqueue(SearchOutboxEvent.EventType.UPSERT, doc["id"], doc)


def enqueue_file_delete(file_id):
    return _enqueue(SearchOutboxEvent.EventType.DELETE, f"file__{file_id}")
