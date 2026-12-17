from datetime import datetime, timedelta, timezone as utc
from unittest.mock import patch
import uuid

from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from users.models import User
from .models import Deployment, Project, Task, Workspace, WorkspaceMembership

NOW = datetime(2026, 12, 17, 12, tzinfo=utc.utc)


class AnalyticsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.clock = patch("workspaces.analytics.timezone.now", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.owner = User.objects.create_user(email="owner@analytics.test", name="Owner")
        self.workspace = Workspace.objects.create(name="Analytics", owner=self.owner)
        self.project = Project.objects.create(name="Project", workspace=self.workspace)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.project_url = f"/api/projects/{self.project.pk}/analytics/"
        self.workspace_url = f"/api/workspaces/{self.workspace.pk}/analytics/"

    def task(self, **kwargs):
        return Task.objects.create(project=self.project, title="Task", **kwargs)

    def test_roles_and_workload_privacy(self):
        self.task(assignee=self.owner)
        for role in ("OWNER", "ADMIN", "MEMBER", "VIEWER"):
            user = self.owner
            if role != "OWNER":
                user = User.objects.create_user(email=f"{role}@analytics.test", name=role)
                WorkspaceMembership.objects.create(workspace=self.workspace, user=user, role=role)
            self.client.force_authenticate(user)
            for url in (self.project_url, self.workspace_url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual("workload" in response.data, role in ("OWNER", "ADMIN"))
                self.assertNotIn("@analytics.test", str(response.data))
                if role in ("MEMBER", "VIEWER"):
                    self.assertNotIn("assignees", str(response.data))
                    self.assertNotIn("unassigned_count", response.data)
                    self.assertNotIn("Former member", str(response.data))

    def test_auth_throttle_membership_validation_order(self):
        outsider = User.objects.create_user(email="outside@analytics.test")
        foreign = Workspace.objects.create(name="Foreign", owner=outsider)
        foreign_project = Project.objects.create(workspace=foreign, name="Foreign")
        for url in (f"/api/projects/{foreign_project.pk}/analytics/", f"/api/workspaces/{foreign.pk}/analytics/"):
            self.assertEqual(self.client.get(url + "?unknown=1").status_code, 404)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.project_url).status_code, 401)
        self.client.force_authenticate(outsider)
        WorkspaceMembership.objects.filter(workspace=self.workspace, user=self.owner).delete()
        self.assertEqual(self.client.get(self.project_url + "?unknown=1").status_code, 404)
        self.assertFalse(WorkspaceMembership.objects.filter(workspace=self.workspace, user=self.owner).exists())
        self.client.force_authenticate(self.owner)
        cache.clear()
        for _ in range(30):
            self.assertEqual(self.client.get(self.project_url + "?unknown=1").status_code, 400)
        response = self.client.get(f"/api/projects/{uuid.uuid4()}/analytics/?unknown=1")
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)

    def test_shared_throttle_and_user_isolation(self):
        for i in range(30):
            self.assertEqual(self.client.get(self.project_url if i % 2 else self.workspace_url).status_code, 200)
        self.assertEqual(self.client.get(self.workspace_url).status_code, 429)
        member = User.objects.create_user(email="other@analytics.test")
        WorkspaceMembership.objects.create(workspace=self.workspace, user=member, role="MEMBER")
        self.client.force_authenticate(member)
        self.assertEqual(self.client.get(self.project_url).status_code, 200)

    def test_date_filter_boundaries(self):
        start = (NOW.date() - timedelta(days=89)).isoformat()
        response = self.client.get(self.project_url, {"date_from": start, "date_to": "2026-12-17"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["cycle_time"]["daily"]), 90)
        invalid = (
            "date_from=2026-09-18&date_to=2026-12-17",
            "date_to=2026-12-18", "date_from=2026-12-17&date_to=2026-12-16",
            "date_from=2026-2-03", "date_from=2026-02-30", "date_to=",
            "date_from=2026-12-01&date_from=2026-12-02", "extra=1",
        )
        for query in invalid:
            response = self.client.get(self.project_url + "?" + query)
            self.assertEqual((response.status_code, response.data["code"]), (400, "INVALID_ANALYTICS_FILTER"))
        default = self.client.get(self.project_url).data
        self.assertEqual(default["date_range"], {"date_from": "2026-11-18", "date_to": "2026-12-17"})

    def test_database_percentiles_utc_buckets_and_exclusions(self):
        finish = datetime(2026, 12, 17, tzinfo=utc.utc)
        for hours in (1, 2, 3, 4):
            task = self.task(status="DONE")
            Task.objects.filter(pk=task.pk).update(created_at=finish - timedelta(hours=hours), completed_at=finish)
        negative = self.task(status="DONE")
        Task.objects.filter(pk=negative.pk).update(created_at=finish, completed_at=finish - timedelta(hours=1))
        missing = self.task(status="DONE")
        Task.objects.filter(pk=missing.pk).update(completed_at=None)
        reopened = self.task(status="DONE")
        reopened.status = "TODO"
        reopened.save()
        self.assertIsNone(reopened.completed_at)
        deleted = self.task(status="DONE")
        deleted.delete()
        for stamp in (finish - timedelta(microseconds=1), finish + timedelta(days=1)):
            task = self.task(status="DONE")
            Task.objects.filter(pk=task.pk).update(created_at=stamp - timedelta(hours=1), completed_at=stamp)
        data = self.client.get(self.project_url, {"date_from": "2026-12-17", "date_to": "2026-12-17"}).data["cycle_time"]
        self.assertEqual(data["sample_count"], 4)
        self.assertEqual(data["median_hours"], 2.5)
        self.assertAlmostEqual(data["p90_hours"], 3.7)
        self.assertEqual(data["daily"][0]["median_hours"], 2.5)
        self.assertEqual(data["daily"][0]["date"], "2026-12-17")

    def test_empty_sample_and_current_state_range_independence(self):
        self.task(due_date=NOW.date() - timedelta(days=1))
        self.task(status="REVIEW", due_date=NOW.date())
        self.task(status="IN_PROGRESS", due_date=NOW.date() + timedelta(days=1))
        self.task(status="DONE", due_date=NOW.date() - timedelta(days=1))
        data = self.client.get(self.project_url, {"date_from": "2026-12-01", "date_to": "2026-12-01"}).data
        self.assertEqual(data["open_tasks_by_status"], {"TODO": 1, "IN_PROGRESS": 1, "REVIEW": 1})
        self.assertEqual(data["overdue_tasks"], 1)
        self.assertEqual(data["workload"]["unassigned_count"], 3)
        self.assertEqual(data["cycle_time"]["sample_count"], 0)
        self.assertIsNone(data["cycle_time"]["median_hours"])
        self.assertIsNone(data["cycle_time"]["p90_hours"])

    def test_workload_cap_and_former_member(self):
        users = User.objects.bulk_create([User(email=f"bulk{i}@analytics.test", name=f"Member {i}") for i in range(51)])
        WorkspaceMembership.objects.bulk_create([WorkspaceMembership(workspace=self.workspace, user=user, role="MEMBER") for user in users])
        Task.objects.bulk_create([Task(project=self.project, number=i + 1, title="Bulk", assignee=user) for i, user in enumerate(users)])
        data = self.client.get(self.project_url).data["workload"]
        self.assertEqual(len(data["assignees"]), 50)
        self.assertTrue(data["truncated"])
        selected = data["assignees"][0]["id"]
        WorkspaceMembership.objects.filter(workspace=self.workspace, user_id=selected).delete()
        data = self.client.get(self.project_url).data["workload"]
        self.assertEqual(next(row["name"] for row in data["assignees"] if row["id"] == selected), "Former member")
        self.assertNotIn("@analytics.test", str(data))

    def test_workspace_project_cap_and_isolation(self):
        Project.objects.bulk_create([Project(workspace=self.workspace, name=f"P{i}") for i in range(200)])
        projects = list(Project.objects.filter(workspace=self.workspace).order_by("id"))
        Task.objects.bulk_create([Task(project=project, number=1, title="Bulk") for project in projects])
        foreign_owner = User.objects.create_user(email="foreign@analytics.test")
        foreign = Workspace.objects.create(owner=foreign_owner, name="Foreign")
        foreign_project = Project.objects.create(workspace=foreign, name="Foreign")
        Task.objects.create(project=foreign_project, title="Private")
        response = self.client.get(self.workspace_url)
        self.assertEqual(response.data["projects"], {"included_count": 200, "limit": 200, "truncated": True})
        self.assertEqual(response.data["open_tasks_by_status"]["TODO"], 200)

    def test_no_writes_deployment_independence_and_query_scaling(self):
        def read():
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(self.project_url)
            self.assertEqual(response.status_code, 200)
            self.assertFalse(any(q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for q in queries))
            return response.data, len(queries)
        small, small_count = read()
        Deployment.objects.create(project=self.project, environment="PRODUCTION", status="SUCCESS",
                                  version="1", recorded_by=self.owner.pk, deployed_at=NOW)
        after, _ = read()
        self.assertEqual(small, after)
        tasks = Task.objects.bulk_create([Task(project=self.project, number=i + 1, title="Bulk", status="DONE") for i in range(500)])
        Task.objects.filter(pk__in=[t.pk for t in tasks]).update(created_at=NOW - timedelta(hours=2), completed_at=NOW)
        large, large_count = read()
        self.assertEqual(large_count, small_count)
        self.assertLessEqual(large_count, 12)
        self.assertEqual(large["cycle_time"]["sample_count"], 500)
        self.assertEqual(large["cycle_time"]["median_hours"], 2)

    def test_statement_timeout_is_local_and_returns_503(self):
        with connection.cursor() as cursor:
            cursor.execute("SHOW statement_timeout")
            previous = cursor.fetchone()[0]
        def slow(*args):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_sleep(0.1)")
        with patch("workspaces.analytics.STATEMENT_TIMEOUT_MS", 10), patch("workspaces.analytics.aggregate", side_effect=slow):
            response = self.client.get(self.project_url)
        self.assertEqual((response.status_code, response.data["code"]), (503, "ANALYTICS_TEMPORARILY_UNAVAILABLE"))
        with connection.cursor() as cursor:
            cursor.execute("SHOW statement_timeout")
            self.assertEqual(cursor.fetchone()[0], previous)
        self.assertEqual(self.client.get(self.project_url).status_code, 200)

    def test_non_utc_clock_and_completion_use_utc_dates(self):
        # Local Dec 18 is still Dec 17 UTC.
        offset_now = datetime.fromisoformat("2026-12-18T00:30:00+05:30")
        task = self.task(status="DONE")
        stamp = datetime.fromisoformat("2026-12-18T00:15:00+05:30")
        Task.objects.filter(pk=task.pk).update(created_at=stamp - timedelta(hours=1), completed_at=stamp)
        with patch("workspaces.analytics.timezone.now", return_value=offset_now):
            response = self.client.get(self.project_url)
        self.assertEqual(response.data["date_range"]["date_to"], "2026-12-17")
        self.assertEqual(response.data["cycle_time"]["daily"][-1]["sample_count"], 1)
        self.assertTrue(response.data["as_of"].endswith("+00:00"))

    def test_workspace_query_count_and_no_domain_writes(self):
        def read():
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(self.workspace_url)
            self.assertEqual(response.status_code, 200)
            self.assertFalse(any(q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for q in queries))
            return response.data, len(queries)
        small, small_count = read()
        projects = Project.objects.bulk_create([Project(workspace=self.workspace, name=f"Bulk{i}") for i in range(50)])
        Task.objects.bulk_create([Task(project=project, number=1, title="Bulk") for project in projects])
        large, large_count = read()
        self.assertEqual(small["open_tasks_by_status"]["TODO"], 0)
        self.assertEqual(large["open_tasks_by_status"]["TODO"], 50)
        self.assertEqual(small_count, large_count)
        self.assertLessEqual(large_count, 12)
