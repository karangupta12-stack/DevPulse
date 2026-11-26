from django.core.management.base import BaseCommand, CommandError

from workspaces.models import Project
from github_sync.sync import (
    GitHubNotConnectedError,
    SyncAlreadyRunningError,
    sync_project_github,
)


class Command(BaseCommand):
    help = "Synchronize GitHub repository snapshots for a project."

    def add_arguments(self, parser):
        parser.add_argument("project_id", type=str, help="UUID of the project to sync")

    def handle(self, *args, **options):
        project_id = options["project_id"]
        try:
            project = Project.objects.get(pk=project_id)
        except Project.DoesNotExist as exc:
            raise CommandError(f"Project {project_id} not found.") from exc

        try:
            result = sync_project_github(project)
        except (GitHubNotConnectedError, SyncAlreadyRunningError) as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Sync finished with status={result.status}: "
                f"commits=+{result.commits.added}/~{result.commits.updated}, "
                f"prs=+{result.pull_requests.added}/~{result.pull_requests.updated}, "
                f"runs=+{result.workflow_runs.added}/~{result.workflow_runs.updated}"
            )
        )
