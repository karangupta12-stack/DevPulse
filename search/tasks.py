"""Celery tasks for processing the search outbox."""
import logging
import threading
import uuid
from datetime import timedelta

from celery import shared_task
from django.db import close_old_connections, transaction
from django.db.models import F, Q
from django.utils import timezone

from .client import delete_document, upsert_document
from .documents import build_current_document
from .models import SearchOutboxEvent

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
LEASE_SECONDS = 300
LEASE_RENEWAL_SECONDS = 60
DISPATCH_BATCH_SIZE = 200


def _backoff_seconds(attempt: int) -> int:
    """Bounded exponential backoff: 10, 30, 90, 270, 810 seconds."""
    return min(10 * (3 ** max(0, attempt - 1)), 900)


def _claim_event(event_id):
    with transaction.atomic():
        event = (
            SearchOutboxEvent.objects.select_for_update()
            .filter(
                id=event_id,
                status=SearchOutboxEvent.Status.PENDING,
            )
            .filter(Q(available_at__isnull=True) | Q(available_at__lte=timezone.now()))
            .first()
        )
        if not event:
            return None

        later_event_exists = SearchOutboxEvent.objects.filter(
            document_id=event.document_id,
        ).filter(
            Q(created_at__gt=event.created_at)
            | Q(created_at=event.created_at, id__gt=event.id)
        ).exists()
        if later_event_exists:
            SearchOutboxEvent.objects.filter(
                id=event.id,
                status=SearchOutboxEvent.Status.PENDING,
            ).update(status=SearchOutboxEvent.Status.DONE, updated_at=timezone.now())
            return None

        earlier_processing_exists = SearchOutboxEvent.objects.filter(
            document_id=event.document_id,
            status__in=[
                SearchOutboxEvent.Status.PENDING,
                SearchOutboxEvent.Status.PROCESSING,
            ],
        ).filter(
            Q(created_at__lt=event.created_at)
            | Q(created_at=event.created_at, id__lt=event.id)
        ).exists()
        if earlier_processing_exists:
            return None

        now = timezone.now()
        lease_token = uuid.uuid4()
        updated = SearchOutboxEvent.objects.filter(
            id=event.id,
            status=SearchOutboxEvent.Status.PENDING,
        ).update(
            status=SearchOutboxEvent.Status.PROCESSING,
            attempts=F("attempts") + 1,
            lease_token=lease_token,
            lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
            available_at=None,
            updated_at=now,
        )
        if not updated:
            return None
        return {
            "id": event.id,
            "event_type": event.event_type,
            "document_id": event.document_id,
            "payload": event.payload,
            "attempt": event.attempts + 1,
            "lease_token": lease_token,
        }


def _renew_lease(event_id, lease_token, stop):
    while not stop.wait(LEASE_RENEWAL_SECONDS):
        close_old_connections()
        now = timezone.now()
        updated = SearchOutboxEvent.objects.filter(
            id=event_id,
            status=SearchOutboxEvent.Status.PROCESSING,
            lease_token=lease_token,
        ).update(
            lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
            updated_at=now,
        )
        close_old_connections()
        if not updated:
            logger.warning("Search outbox lease was lost for event %s", event_id)
            return


def _finish_failure(event, exc):
    status_value = (
        SearchOutboxEvent.Status.FAILED
        if event["attempt"] >= MAX_ATTEMPTS
        else SearchOutboxEvent.Status.PENDING
    )
    now = timezone.now()
    retry_at = (
        now + timedelta(seconds=_backoff_seconds(event["attempt"]))
        if status_value == SearchOutboxEvent.Status.PENDING
        else None
    )
    updated = SearchOutboxEvent.objects.filter(
        id=event["id"],
        status=SearchOutboxEvent.Status.PROCESSING,
        lease_token=event["lease_token"],
    ).update(
        status=status_value,
        last_error=str(exc)[:500],
        lease_token=None,
        lease_expires_at=None,
        available_at=retry_at,
        updated_at=now,
    )
    if not updated:
        logger.warning("Could not record failure for expired search event %s", event["id"])
        return

    if status_value == SearchOutboxEvent.Status.FAILED:
        logger.error("Search outbox event %s permanently failed: %s", event["id"], exc)
    else:
        transaction.on_commit(
            lambda: _schedule_retry(event["id"], _backoff_seconds(event["attempt"]))
        )


def _schedule_retry(event_id, countdown):
    try:
        process_outbox_event.apply_async(
            args=[str(event_id)],
            countdown=countdown,
        )
    except Exception:
        logger.exception("Could not schedule retry for search event %s", event_id)


@shared_task(bind=True, name="search.process_outbox_event", max_retries=0)
def process_outbox_event(self, event_id: str):
    """Process one event under an expiring, renewable lease."""
    event = _claim_event(event_id)
    if not event:
        return

    stop_heartbeat = threading.Event()
    heartbeat = threading.Thread(
        target=_renew_lease,
        args=(event["id"], event["lease_token"], stop_heartbeat),
        daemon=True,
    )
    heartbeat.start()
    try:
        current_document = build_current_document(event["document_id"])
        if current_document is None:
            succeeded = delete_document(event["document_id"])
        else:
            succeeded = upsert_document(current_document)
        if succeeded is not True:
            raise RuntimeError("Meilisearch did not confirm the search operation.")

        updated = SearchOutboxEvent.objects.filter(
            id=event["id"],
            status=SearchOutboxEvent.Status.PROCESSING,
            lease_token=event["lease_token"],
        ).update(
            status=SearchOutboxEvent.Status.DONE,
            lease_token=None,
            lease_expires_at=None,
            last_error="",
            updated_at=timezone.now(),
        )
        if not updated:
            raise RuntimeError(f"Search outbox lease expired for event {event['id']}.")
    except Exception as exc:
        with transaction.atomic():
            _finish_failure(event, exc)
    except BaseException:
        logger.exception("Worker interrupted while processing search event %s", event_id)
        raise
    finally:
        stop_heartbeat.set()
        heartbeat.join(timeout=1)


@shared_task(name="search.dispatch_pending_outbox")
def dispatch_pending_outbox():
    """Reclaim expired leases and dispatch pending events in bounded batches."""
    now = timezone.now()
    with transaction.atomic():
        expired_ids = list(
            SearchOutboxEvent.objects.filter(
                status=SearchOutboxEvent.Status.PROCESSING,
                lease_expires_at__lte=now,
            )
            .order_by("lease_expires_at")
            .values_list("id", flat=True)[:DISPATCH_BATCH_SIZE]
        )
        for event_id, attempts in SearchOutboxEvent.objects.filter(
            id__in=expired_ids
        ).values_list("id", "attempts"):
            SearchOutboxEvent.objects.filter(
                id=event_id,
                status=SearchOutboxEvent.Status.PROCESSING,
                lease_expires_at__lte=now,
            ).update(
                status=(
                    SearchOutboxEvent.Status.FAILED
                    if attempts >= MAX_ATTEMPTS
                    else SearchOutboxEvent.Status.PENDING
                ),
                last_error="Processing lease expired",
                lease_token=None,
                lease_expires_at=None,
                available_at=(
                    now if attempts < MAX_ATTEMPTS else None
                ),
                updated_at=now,
            )

    pending_ids = list(
        SearchOutboxEvent.objects.filter(
            status=SearchOutboxEvent.Status.PENDING,
            attempts__lt=MAX_ATTEMPTS,
        ).filter(Q(available_at__isnull=True) | Q(available_at__lte=now))
        .order_by("created_at", "id")
        .values_list("id", flat=True)[:DISPATCH_BATCH_SIZE]
    )
    dispatched = 0
    for event_id in pending_ids:
        try:
            process_outbox_event.delay(str(event_id))
            dispatched += 1
        except Exception:
            logger.exception("Failed to dispatch pending search event %s", event_id)
    return dispatched
