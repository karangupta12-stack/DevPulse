from datetime import date, datetime, timedelta, timezone as dt_timezone
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from django.db import IntegrityError, transaction, connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from users.models import User
from workspaces.models import Project, Task, Workspace, WorkspaceMembership
from .health import all_signals, ci_stability, detect, pr_health, task_velocity, weighted_score, signal
from .health_service import HealthBusy, HealthThrottled, clear_repository_health, github_freshness, recompute
from .models import EngineeringAlert, GitHubConnection, GitHubPullRequest, GitHubWorkflowRun, HealthSnapshot

NOW = datetime(2026, 12, 3, 12, tzinfo=dt_timezone.utc)


class PureHealthTests(TestCase):
    def test_label_requires_fifty_weight(self):
        v = signal("task_velocity", 100, "OK", {}, "")
        p = signal("pr_health", 100, "OK", {}, "")
        c = signal("ci_stability", 100, "OK", {}, "")
        self.assertIsNone(weighted_score({"v": v})["label"])
        self.assertIsNone(weighted_score({"v": v, "p": p})["label"])
        self.assertEqual(weighted_score({"p": p, "c": c})["label"], "Healthy")

    def test_pr_component_scores(self):
        prs = [{"number": 1, "state": "open", "created_at": NOW-timedelta(hours=10), "first_review_at": NOW-timedelta(hours=5), "review_checked_at": NOW},
               {"number": 2, "state": "open", "created_at": NOW-timedelta(hours=100), "first_review_at": None, "review_checked_at": NOW}]
        evidence = pr_health(prs, NOW, True)["evidence"]
        self.assertEqual(evidence["age_score"], 50)
        self.assertEqual(evidence["review_score"], 50)
    def test_unavailable_and_zero_are_distinct(self):
        empty = all_signals(0, [], [], [], NOW, False)
        self.assertIsNone(empty["score"])
        self.assertEqual(empty["available_weight"], 0)
        zero = task_velocity(1, [NOW - timedelta(days=15)], NOW)
        self.assertEqual(zero["score"], 0)
        self.assertTrue(zero["available"])

    def test_weighted_score_renormalizes_and_rounds(self):
        result = weighted_score({"a": signal("task_velocity", 50, "CALCULATED", {}, "x"),
                                 "b": signal("pr_health", 100, "CALCULATED", {}, "y")})
        self.assertEqual(result["score"], 77.78)
        self.assertEqual(result["available_weight"], 45)

    def test_velocity_windows_and_future_exclusion(self):
        dates = [NOW, NOW - timedelta(days=7), NOW - timedelta(days=35), NOW + timedelta(seconds=1)]
        result = task_velocity(4, dates, NOW)
        self.assertEqual(result["evidence"]["current_count"], 2)
        self.assertEqual(result["evidence"]["historical_count"], 1)
        self.assertEqual(result["score"], 100)

    def test_pr_review_requires_confirmed_absence_after_72_hours(self):
        pr = {"number": 3, "state": "open", "created_at": NOW - timedelta(hours=73),
              "first_review_at": None, "review_checked_at": NOW - timedelta(hours=2)}
        self.assertIsNone(pr_health([pr], NOW, True)["evidence"]["review_score"])
        self.assertEqual(detect([], [pr], [], [], NOW, True)[0], {})
        pr["review_checked_at"] = NOW
        self.assertEqual(pr_health([pr], NOW, True)["evidence"]["review_score"], 0)
        self.assertIn("PR_REVIEW_DELAY:3", detect([], [pr], [], [], NOW, True)[0])
        pr["created_at"] = NOW - timedelta(hours=72)
        self.assertNotIn("PR_REVIEW_DELAY:3", detect([], [pr], [], [], NOW, True)[0])

    def test_ci_eligibility_and_failure_classification(self):
        runs = [{"status": "completed", "conclusion": c, "ended_at": NOW} for c in
                ["success", "success", "failure", "neutral", "cancelled", "skipped"]]
        self.assertEqual(ci_stability(runs, NOW, True)["evidence"]["eligible_count"], 4)
        self.assertNotIn("CI_FAILURE_RATE", detect([], [], runs, [], NOW, True)[0])
        runs[1]["conclusion"] = "timed_out"
        self.assertIn("CI_FAILURE_RATE", detect([], [], runs, [], NOW, True)[0])

    def test_ci_exactly_forty_percent_is_not_alerted(self):
        runs = [{"status": "completed", "conclusion": c, "ended_at": NOW} for c in
                ["failure", "timed_out", "success", "success", "neutral"]]
        self.assertNotIn("CI_FAILURE_RATE", detect([], [], runs, [], NOW, True)[0])
        runs[4]["conclusion"] = "startup_failure"
        self.assertIn("CI_FAILURE_RATE", detect([], [], runs, [], NOW, True)[0])

    def test_inactivity_and_date_deadline_boundaries(self):
        task = {"id": "task", "number": 1, "status": "TODO", "due_date": date(2026, 12, 4)}
        observed, _ = detect([task], [], [], [NOW - timedelta(days=5)], NOW, True)
        self.assertIn("INACTIVITY", observed)
        self.assertIn("TASK_DEADLINE:task", observed)
        observed, availability = detect([], [], [], [], NOW, True)
        self.assertNotIn("INACTIVITY", observed)
        self.assertEqual(availability["inactivity"], "NO_RELIABLE_ACTIVITY")

    @override_settings(TIME_ZONE="Asia/Kolkata")
    def test_date_deadline_exactly_forty_eight_hours_ahead(self):
        task = {"id": "task", "number": 1, "status": "TODO", "due_date": date(2026, 12, 4)}
        boundary = datetime(2026, 12, 2, 18, 30, tzinfo=dt_timezone.utc)
        self.assertIn("TASK_DEADLINE:task", detect([task], [], [], [], boundary, False)[0])
        self.assertNotIn("TASK_DEADLINE:task", detect([task], [], [], [], boundary - timedelta(seconds=1), False)[0])


class HealthPersistenceTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(email="health@example.com", password="testpass123")
        self.workspace = Workspace.objects.create(name="Health", owner=self.owner)
        self.project = Project.objects.create(name="Health", workspace=self.workspace)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    @override_settings(CORS_ALLOWED_ORIGINS=["http://localhost:5173"])
    def test_health_throttle_exposes_retry_after_to_allowed_origin(self):
        with patch("github_sync.health_views.HealthReadThrottle.allow_request", return_value=False), patch("github_sync.health_views.HealthReadThrottle.wait", return_value=30):
            response = self.client.get(f"/api/projects/{self.project.pk}/health/", HTTP_ORIGIN="http://localhost:5173")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "30")
        self.assertIn("retry-after", response["Access-Control-Expose-Headers"].lower())

    def test_get_recompute_failure_is_sanitized(self):
        path = f"/api/projects/{self.project.pk}/health/"
        with patch("github_sync.health_views.recompute", side_effect=ValueError("secret")):
            with self.assertLogs("github_sync.health_views", level="ERROR") as logs:
                response = self.client.get(path)
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("secret", str(response.data) + str(logs.output))
            recompute(self.project.pk, now=timezone.now())
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["recompute_status"], "unavailable")

    def test_throttle_retry_after_headers(self):
        for path, method, cls in [("health/", "get", "HealthReadThrottle"), ("alerts/", "get", "HealthReadThrottle"), ("health/recompute/", "post", "HealthManualThrottle")]:
            with patch(f"github_sync.health_views.{cls}.allow_request", return_value=False), patch(f"github_sync.health_views.{cls}.wait", return_value=12.2):
                response = getattr(self.client, method)(f"/api/projects/{self.project.pk}/{path}")
                self.assertEqual(response.status_code, 429)
                self.assertEqual(response["Retry-After"], "13")

    def test_alert_query_validation_and_page_cap(self):
        path = f"/api/projects/{self.project.pk}/alerts/"
        self.assertEqual(self.client.get(path, {"ordering": "message"}).status_code, 400)
        self.assertEqual(self.client.get(path, {"page_size": 500}).data["page_size"], 100)

    def test_reopened_task_clears_velocity_completion(self):
        task = Task.objects.create(project=self.project, title="Done", status="DONE")
        task.status = "TODO"
        task.save()
        task.refresh_from_db()
        self.assertIsNone(task.completed_at)
        snapshot, _ = recompute(self.project.pk, now=timezone.now())
        self.assertEqual(snapshot.breakdown["task_velocity"]["evidence"]["current_count"], 0)

    def test_pr_links_merged_prs_and_ci_do_not_affect_velocity(self):
        from .models import TaskGitHubLink
        task = Task.objects.create(project=self.project, title="Open")
        now = timezone.now()
        GitHubConnection.objects.create(project=self.project, owner="a", repo="b", encrypted_token="x", last_sync_status="SUCCESS", last_successful_synced_at=now)
        pr = GitHubPullRequest.objects.create(project=self.project, number=1, title="Merged", state="closed", created_at=now-timedelta(days=1), merged_at=now)
        TaskGitHubLink.objects.create(task=task, pull_request=pr)
        for number in range(3):
            GitHubWorkflowRun.objects.create(project=self.project, run_id=number, status="completed", conclusion="success", ended_at=now)
        snapshot, _ = recompute(self.project.pk, now=now)
        self.assertEqual(snapshot.breakdown["task_velocity"]["evidence"]["current_count"], 0)
        self.assertIsNone(snapshot.breakdown["task_velocity"]["score"])

    def test_fresh_get_does_not_calculate_and_stale_get_calculates(self):
        path = f"/api/projects/{self.project.pk}/health/"
        with patch("github_sync.health_service.all_signals_from_counts", wraps=__import__("github_sync.health_service", fromlist=["all_signals_from_counts"]).all_signals_from_counts) as calculate:
            self.client.get(path)
            self.assertEqual(calculate.call_count, 1)
            self.client.get(path)
            self.assertEqual(calculate.call_count, 1)
            HealthSnapshot.objects.filter(project=self.project).update(computed_at=timezone.now()-timedelta(hours=2))
            Project.objects.filter(pk=self.project.pk).update(health_last_attempt_at=None)
            self.client.get(path)
            self.assertEqual(calculate.call_count, 2)

    def test_snapshot_upsert_cooldown_and_hour_bucket(self):
        first, state = recompute(self.project.pk, now=NOW)
        self.assertEqual(state, "computed")
        with self.assertRaises(HealthThrottled):
            recompute(self.project.pk, now=NOW + timedelta(seconds=30))
        second, _ = recompute(self.project.pk, now=NOW + timedelta(minutes=2))
        self.assertEqual(first.pk, second.pk)
        third, _ = recompute(self.project.pk, now=NOW + timedelta(hours=1))
        self.assertNotEqual(first.pk, third.pk)
        self.assertEqual(HealthSnapshot.objects.filter(project=self.project).count(), 2)

    def test_alert_reconcile_severity_resolution_and_recurrence(self):
        task = Task.objects.create(project=self.project, title="Private title", due_date=date(2026, 12, 4))
        recompute(self.project.pk, now=NOW)
        alert = EngineeringAlert.objects.get(project=self.project, status="OPEN")
        self.assertNotIn("Private title", alert.message)
        first_seen = alert.first_seen
        recompute(self.project.pk, now=NOW + timedelta(hours=37))
        alert.refresh_from_db()
        self.assertEqual(alert.severity, "HIGH")
        self.assertEqual(alert.first_seen, first_seen)
        task.status = "DONE"
        task.save()
        recompute(self.project.pk, now=NOW + timedelta(hours=38))
        alert.refresh_from_db()
        self.assertEqual(alert.status, "RESOLVED")
        task.status = "TODO"
        task.save()
        recompute(self.project.pk, now=NOW + timedelta(hours=39))
        self.assertEqual(EngineeringAlert.objects.filter(project=self.project, status="OPEN").count(), 1)

    def test_conditional_unique_open_alert(self):
        fields = {"project": self.project, "type": "INACTIVITY", "severity": "MEDIUM",
                  "fingerprint": "INACTIVITY", "message": "test", "first_seen": NOW, "last_seen": NOW}
        EngineeringAlert.objects.create(**fields)
        with self.assertRaises(IntegrityError), transaction.atomic():
            EngineeringAlert.objects.create(**fields)

    def test_nonmember_is_404_and_member_manual_is_403(self):
        outsider = User.objects.create_user(email="outsider@example.com", password="testpass123")
        self.client.force_authenticate(outsider)
        for path in (f"/api/projects/{self.project.pk}/health/", f"/api/projects/{self.project.pk}/alerts/"):
            self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.post(f"/api/projects/{self.project.pk}/health/recompute/").status_code, 404)
        WorkspaceMembership.objects.filter(workspace=self.workspace, user=self.owner).delete()
        self.assertEqual(self.client.get(f"/api/projects/{self.project.pk}/health/").status_code, 404)
        self.assertFalse(WorkspaceMembership.objects.filter(workspace=self.workspace, user=self.owner).exists())
        WorkspaceMembership.objects.create(workspace=self.workspace, user=outsider, role="MEMBER")
        self.assertEqual(self.client.post(f"/api/projects/{self.project.pk}/health/recompute/").status_code, 403)

    def test_all_workspace_roles_can_read_and_only_admins_recompute(self):
        for role in ("ADMIN", "MEMBER", "VIEWER"):
            user = User.objects.create_user(email=f"{role.lower()}@example.com", password="testpass123")
            WorkspaceMembership.objects.create(workspace=self.workspace, user=user, role=role)
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get(f"/api/projects/{self.project.pk}/health/").status_code, 200)
            self.assertEqual(self.client.get(f"/api/projects/{self.project.pk}/alerts/").status_code, 200)
            if role == "ADMIN":
                # GET may already have recomputed, so authorization is evidenced by cooldown rather than 403.
                self.assertIn(self.client.post(f"/api/projects/{self.project.pk}/health/recompute/").status_code, (200, 429))
            else:
                self.assertEqual(self.client.post(f"/api/projects/{self.project.pk}/health/recompute/").status_code, 403)

    def test_project_scoping_excludes_other_project_observations(self):
        other = Project.objects.create(name="Other", workspace=self.workspace)
        Task.objects.create(project=other, title="Other task", status="DONE")
        EngineeringAlert.objects.create(project=other, type="INACTIVITY", severity="MEDIUM",
            fingerprint="INACTIVITY", message="Other alert", first_seen=NOW, last_seen=NOW)
        snapshot, _ = recompute(self.project.pk, now=NOW)
        self.assertEqual(snapshot.breakdown["task_velocity"]["evidence"]["task_count"], 0)
        self.assertEqual(self.client.get(f"/api/projects/{self.project.pk}/alerts/").data["count"], 0)

    def test_manual_endpoint_cooldown_and_rejects_supplied_score(self):
        path = f"/api/projects/{self.project.pk}/health/recompute/"
        self.assertEqual(self.client.post(path, {"score": 100}, format="json").status_code, 400)
        self.assertEqual(self.client.post(path).status_code, 200)
        response = self.client.post(path)
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)

    def test_no_outbound_calls_or_task_mutation(self):
        task = Task.objects.create(project=self.project, title="Safe")
        with patch("github_sync.client.GitHubClient", side_effect=AssertionError("network")):
            recompute(self.project.pk, now=NOW)
        task.refresh_from_db()
        self.assertEqual(task.status, "TODO")
        self.assertIsNone(task.completed_at)

    def test_failed_attempt_gate_survives_atomic_rollback(self):
        with patch("github_sync.health_service.detect", side_effect=ValueError("forced")):
            with self.assertRaises(ValueError):
                recompute(self.project.pk, now=NOW)
        self.assertFalse(HealthSnapshot.objects.filter(project=self.project).exists())
        self.project.refresh_from_db()
        self.assertEqual(self.project.health_last_attempt_at, NOW)
        with self.assertRaises(HealthThrottled):
            recompute(self.project.pk, now=NOW + timedelta(seconds=10))

    def test_alert_write_failure_rolls_back_snapshot(self):
        Task.objects.create(project=self.project, title="Deadline", due_date=date(2026, 12, 4))
        with patch("github_sync.health_service.EngineeringAlert.objects.bulk_create", side_effect=ValueError("forced")):
            with self.assertRaises(ValueError):
                recompute(self.project.pk, now=NOW)
        self.assertFalse(HealthSnapshot.objects.filter(project=self.project).exists())
        self.assertFalse(EngineeringAlert.objects.filter(project=self.project).exists())

    def test_active_sync_returns_busy_without_snapshot(self):
        GitHubConnection.objects.create(project=self.project, owner="octocat", repo="repo",
            encrypted_token="encrypted", last_sync_status="RUNNING", sync_lock_until=NOW + timedelta(minutes=1))
        with self.assertRaises(HealthBusy):
            recompute(self.project.pk, now=NOW)
        self.assertFalse(HealthSnapshot.objects.filter(project=self.project).exists())

    def test_unknown_github_data_preserves_existing_alert(self):
        alert = EngineeringAlert.objects.create(project=self.project, type="INACTIVITY", severity="MEDIUM",
            fingerprint="INACTIVITY", message="Previously observed", first_seen=NOW, last_seen=NOW)
        recompute(self.project.pk, now=NOW + timedelta(hours=1))
        alert.refresh_from_db()
        self.assertEqual(alert.status, "OPEN")
        self.assertEqual(alert.last_seen, NOW)

    def test_insufficient_ci_sample_preserves_existing_alert(self):
        GitHubConnection.objects.create(project=self.project, owner="octocat", repo="repo",
            encrypted_token="encrypted", last_sync_status="SUCCESS", last_synced_at=NOW, last_successful_synced_at=NOW)
        alert = EngineeringAlert.objects.create(project=self.project, type="CI_FAILURE_RATE", severity="HIGH",
            fingerprint="CI_FAILURE_RATE", message="Previously observed", first_seen=NOW, last_seen=NOW)
        recompute(self.project.pk, now=NOW + timedelta(minutes=1))
        alert.refresh_from_db()
        self.assertEqual(alert.status, "OPEN")
        self.assertEqual(alert.last_seen, NOW)

    def test_partial_sync_preserves_last_success_timestamp_without_claiming_freshness(self):
        connection = GitHubConnection.objects.create(project=self.project, owner="octocat", repo="repo",
            encrypted_token="encrypted", last_sync_status="PARTIAL", last_synced_at=NOW,
            last_successful_synced_at=NOW - timedelta(hours=2))
        fresh, synced = github_freshness(connection, NOW)
        self.assertTrue(fresh)
        self.assertEqual(synced, NOW - timedelta(hours=2))
        snapshot, _ = recompute(self.project.pk, now=NOW)
        self.assertEqual(snapshot.data_synced_at, NOW - timedelta(hours=2))
        self.assertIsNone(snapshot.breakdown["pr_health"]["score"])

    def test_repository_reset_preserves_task_alerts(self):
        task = Task.objects.create(project=self.project, title="Deadline", due_date=date(2026, 12, 4))
        recompute(self.project.pk, now=NOW)
        EngineeringAlert.objects.create(project=self.project, type="INACTIVITY", severity="MEDIUM",
            fingerprint="INACTIVITY", message="Previously observed", first_seen=NOW, last_seen=NOW)
        clear_repository_health(self.project.pk)
        self.assertFalse(HealthSnapshot.objects.filter(project=self.project).exists())
        self.assertEqual(list(EngineeringAlert.objects.filter(project=self.project).values_list("type", flat=True)), ["TASK_DEADLINE"])

    def test_query_count_does_not_grow_with_tasks(self):
        with CaptureQueriesContext(connection) as small:
            recompute(self.project.pk, now=NOW)
        for i in range(25):
            Task.objects.create(project=self.project, title=f"Task {i}", due_date=date(2026, 12, 4))
        with CaptureQueriesContext(connection) as large:
            recompute(self.project.pk, now=NOW + timedelta(minutes=2))
        self.assertLessEqual(len(large) - len(small), 3)

    def test_pruning_older_than_90_days(self):
        old = HealthSnapshot.objects.create(project=self.project, score=None, computed_at=NOW - timedelta(days=91),
            hour_bucket=(NOW - timedelta(days=91)).replace(minute=0, second=0, microsecond=0))
        recompute(self.project.pk, now=NOW)
        self.assertFalse(HealthSnapshot.objects.filter(pk=old.pk).exists())

    def test_sync_recompute_success_partial_failure_and_exception(self):
        from .sync import sync_project_github
        from .client import GitHubClientError
        GitHubConnection.objects.create(project=self.project, owner="octocat", repo="repo", encrypted_token="x")
        with patch("github_sync.sync.decrypt_token", return_value="token"), patch("github_sync.sync.GitHubClient") as factory, patch("github_sync.health_service.recompute") as compute:
            client = factory.return_value
            client.fetch_commits.return_value = []
            client.fetch_pull_requests.return_value = []
            client.fetch_workflow_runs.return_value = []
            self.assertEqual(sync_project_github(self.project).status, "SUCCESS")
            compute.assert_called_once_with(self.project.pk, bypass_cooldown=True)
            compute.reset_mock()
            client.fetch_commits.side_effect = GitHubClientError("failed")
            self.assertEqual(sync_project_github(self.project).status, "PARTIAL")
            compute.assert_not_called()
            client.fetch_pull_requests.side_effect = GitHubClientError("failed")
            client.fetch_workflow_runs.side_effect = GitHubClientError("failed")
            self.assertEqual(sync_project_github(self.project).status, "FAILED")
            compute.assert_not_called()
            client.fetch_commits.side_effect = client.fetch_pull_requests.side_effect = client.fetch_workflow_runs.side_effect = None
            compute.side_effect = ValueError("sensitive")
            with self.assertLogs("github_sync.sync", level="ERROR") as logs:
                self.assertEqual(sync_project_github(self.project).status, "SUCCESS")
            self.assertNotIn("sensitive", str(logs.output))
            self.assertEqual(GitHubConnection.objects.get(project=self.project).last_sync_status, "SUCCESS")


class HealthConcurrencyTests(TransactionTestCase):
    def test_competing_recomputes_share_database_gate(self):
        owner = User.objects.create_user(email="concurrency@example.com", password="testpass123")
        workspace = Workspace.objects.create(name="Concurrent", owner=owner)
        project = Project.objects.create(name="Concurrent", workspace=workspace)
        entered, release = Event(), Event()
        from github_sync import health_service
        original = health_service.all_signals_from_counts

        def delayed(*args):
            entered.set()
            self.assertTrue(release.wait(5))
            return original(*args)

        with patch("github_sync.health_service.all_signals_from_counts", side_effect=delayed):
            def run():
                try:
                    return recompute(project.pk, now=NOW)
                finally:
                    connections.close_all()
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(run)
                self.assertTrue(entered.wait(5))
                second = pool.submit(run)
                release.set()
                self.assertEqual(first.result(timeout=10)[1], "computed")
                with self.assertRaises(HealthThrottled):
                    second.result(timeout=10)
        self.assertEqual(HealthSnapshot.objects.filter(project=project).count(), 1)
