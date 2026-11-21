import logging

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from search.models import SearchOutboxEvent
from search.tasks import dispatch_pending_outbox

logger = logging.getLogger(__name__)
MAX_REPLAY_BATCH = 500


class Command(BaseCommand):
    help = "Requeue a bounded batch of permanently failed search outbox events."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)
        parser.add_argument("--event-id")

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= MAX_REPLAY_BATCH:
            raise CommandError(f"--limit must be between 1 and {MAX_REPLAY_BATCH}.")

        queryset = SearchOutboxEvent.objects.filter(
            status=SearchOutboxEvent.Status.FAILED
        ).order_by("created_at", "id")
        if options["event_id"]:
            queryset = queryset.filter(id=options["event_id"])

        with transaction.atomic():
            events = list(
                queryset.select_for_update(skip_locked=True)[:limit]
            )
            for event in events:
                event.status = SearchOutboxEvent.Status.PENDING
                event.attempts = 0
                event.last_error = ""
                event.lease_token = None
                event.lease_expires_at = None
                event.available_at = None
                event.updated_at = timezone.now()
            SearchOutboxEvent.objects.bulk_update(
                events,
                [
                    "status",
                    "attempts",
                    "last_error",
                    "lease_token",
                    "lease_expires_at",
                    "available_at",
                    "updated_at",
                ],
            )
            if events:
                transaction.on_commit(self._dispatch_watchdog)

        self.stdout.write(f"Requeued {len(events)} failed search event(s).")

    @staticmethod
    def _dispatch_watchdog():
        try:
            dispatch_pending_outbox.delay()
        except Exception:
            logger.exception("Could not dispatch watchdog after replaying failed events.")
