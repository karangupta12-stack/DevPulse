from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from .models import Project, Task, Workspace


class TaskNumberingConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="numbering-owner@projectos.io",
            name="Numbering Owner",
            password="Password123!",
        )
        self.workspace = Workspace.objects.create(
            name="Numbering Workspace",
            owner=self.user,
        )
        self.project = Project.objects.create(
            workspace=self.workspace,
            name="Numbering Project",
        )

    def test_concurrent_creates_allocate_distinct_sequential_numbers(self):
        if not connection.features.has_select_for_update:
            self.skipTest("The configured database does not support row locking.")

        barrier = Barrier(2)
        project_id = self.project.pk

        def create_task(title):
            connections.close_all()
            try:
                barrier.wait(timeout=10)
                return Task.objects.create(
                    project_id=project_id,
                    title=title,
                ).number
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(create_task, "Concurrent task one"),
                executor.submit(create_task, "Concurrent task two"),
            ]
            numbers = sorted(future.result(timeout=20) for future in futures)

        self.assertEqual(numbers, [1, 2])

    def test_deleted_highest_number_is_not_reused(self):
        first = Task.objects.create(project=self.project, title="First")
        second = Task.objects.create(project=self.project, title="Second")
        second.delete()

        replacement = Task.objects.create(project=self.project, title="Replacement")

        self.assertGreater(replacement.number, second.number)
        self.assertEqual(replacement.number, 3)
        self.assertEqual(first.number, 1)


class TaskTrackingMigrationTests(TransactionTestCase):
    migrate_from = ("workspaces", "0007_remove_projectfile_file_url")
    migrate_to = ("workspaces", "0010_finalize_task_tracking")

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            email="migration-owner@projectos.io",
            name="Migration Owner",
            password="Password123!",
        )
        MigrationExecutor(connection).migrate([self.migrate_from])
        old_apps = MigrationExecutor(connection).loader.project_state(
            [self.migrate_from]
        ).apps
        Workspace = old_apps.get_model("workspaces", "Workspace")
        Project = old_apps.get_model("workspaces", "Project")
        Task = old_apps.get_model("workspaces", "Task")

        workspace = Workspace.objects.create(
            name="Migration Workspace",
            slug="migration-workspace",
            owner_id=self.user.pk,
        )
        self.project = Project.objects.create(
            workspace_id=workspace.pk,
            name="Migration Project",
        )
        self.other_project = Project.objects.create(
            workspace_id=workspace.pk,
            name="Other Migration Project",
        )

        now = timezone.now()
        self.task_specs = [
            (self.project.pk, "Earlier done", "DONE", now, now - timedelta(days=1)),
            (self.project.pk, "Earlier todo", "TODO", now, now),
            (
                self.project.pk,
                "Later done",
                "DONE",
                now + timedelta(seconds=1),
                now + timedelta(seconds=2),
            ),
            (
                self.other_project.pk,
                "Other project done",
                "DONE",
                now,
                now + timedelta(seconds=3),
            ),
        ]
        self.old_tasks = []
        for project_id, title, status, created_at, updated_at in self.task_specs:
            task = Task.objects.create(
                project_id=project_id,
                title=title,
                status=status,
            )
            Task.objects.filter(pk=task.pk).update(
                created_at=created_at,
                updated_at=updated_at,
            )
            self.old_tasks.append(
                (task.pk, project_id, status, created_at, updated_at)
            )

        MigrationExecutor(connection).migrate([self.migrate_to])

    def tearDown(self):
        MigrationExecutor(connection).migrate([self.migrate_to])
        super().tearDown()

    def test_backfills_ordered_numbers_and_approximate_completion_times(self):
        new_apps = MigrationExecutor(connection).loader.project_state(
            [self.migrate_to]
        ).apps
        Task = new_apps.get_model("workspaces", "Task")

        for project_id in {spec[1] for spec in self.old_tasks}:
            expected = sorted(
                [spec for spec in self.old_tasks if spec[1] == project_id],
                key=lambda spec: (spec[3], str(spec[0])),
            )
            actual = list(
                Task.objects.filter(project_id=project_id)
                .order_by("number")
                .values_list("id", "number", "status", "completed_at", "updated_at")
            )
            self.assertEqual(
                [(str(row[0]), row[1]) for row in actual],
                [(str(spec[0]), number) for number, spec in enumerate(expected, 1)],
            )
            for row, spec in zip(actual, expected):
                _, _, task_status, completed_at, updated_at = row
                self.assertEqual(
                    completed_at,
                    updated_at if task_status == "DONE" else None,
                )
                if task_status == "DONE":
                    self.assertEqual(completed_at, spec[4])
