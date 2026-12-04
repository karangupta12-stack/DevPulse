import uuid

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from datetime import timedelta

from github_sync.health_service import HealthBusy, HealthThrottled, recompute
from github_sync.models import HealthSnapshot
from workspaces.models import Project


class Command(BaseCommand):
    help = "Recompute cached health for one project or all projects."

    def add_arguments(self, parser):
        choice = parser.add_mutually_exclusive_group(required=True)
        choice.add_argument("--project", type=str)
        choice.add_argument("--all", action="store_true")

    def handle(self, *args, **options):
        if options["project"]:
            try:
                selected = uuid.UUID(options["project"])
            except ValueError as exc:
                raise CommandError("Invalid project UUID.") from exc
            if not Project.objects.filter(pk=selected).exists():
                raise CommandError("Project not found.")
            ids = [selected]
        else:
            ids = Project.objects.order_by("id").values_list("id", flat=True).iterator(chunk_size=100)
        computed = skipped = failed = 0
        for project_id in ids:
            try:
                _, state = recompute(project_id)
                computed += state == "computed"
                skipped += state != "computed"
            except (HealthBusy, HealthThrottled):
                skipped += 1
            except Exception as exc:
                failed += 1
                self.stderr.write(f"Project {project_id}: {type(exc).__name__}")
        # This also prunes inactive projects when --all is explicitly requested.
        HealthSnapshot.objects.filter(computed_at__lt=timezone.now() - timedelta(days=90)).delete()
        self.stdout.write(f"computed={computed} skipped={skipped} failed={failed}")
        if failed:
            raise CommandError(f"{failed} recomputes failed.")
