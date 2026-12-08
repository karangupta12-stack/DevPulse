from datetime import timedelta, timezone as dt_timezone
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from audit.models import AuditLog


class Command(BaseCommand):
    help = 'Delete audit rows strictly older than the retention cutoff, in batches of 1000.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=180)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        days = options['days']
        if not 1 <= days <= 36500:
            raise CommandError('days must be between 1 and 36500.')
        cutoff = timezone.now().astimezone(dt_timezone.utc) - timedelta(days=days)
        rows = AuditLog.objects.filter(occurred_at__lt=cutoff)
        if options['dry_run']:
            self.stdout.write(f'Dry run: {rows.count()} eligible; cutoff {cutoff.isoformat()}')
            return
        total = 0
        while ids := list(rows.order_by('occurred_at', 'id').values_list('id', flat=True)[:1000]):
            deleted, _ = AuditLog.objects.filter(id__in=ids, occurred_at__lt=cutoff).delete()
            total += deleted
        self.stdout.write(f'Deleted {total}; cutoff {cutoff.isoformat()}')
