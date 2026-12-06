from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.core.cache import cache
from django.db import connection
from django.utils import timezone as django_timezone
from rest_framework.test import APIClient
from users.models import User
from workspaces.models import Workspace, Project, Task, WorkspaceMembership
from notifications.models import Notification
from .models import GitHubConnection, GitHubWorkflowRun, GitHubPullRequest, HealthSnapshot, EngineeringAlert, TaskGitHubLink
from .recommendations import evaluate_recommendations, recommendations
from .health_service import recompute
from .trends import weekly_trends

NOW = datetime(2026, 1, 7, 12, tzinfo=timezone.utc)


class TrendRecommendationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="trends@example.com", password="password123")
        self.project = Project.objects.create(name="p", workspace=Workspace.objects.create(name="w", owner=self.user))
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_recompute_preserves_ci_alert_and_reports_unavailable_detector(self):
        now = django_timezone.now()
        first = now - timedelta(minutes=2)
        GitHubConnection.objects.create(project=self.project, owner="a", repo="b",
            last_sync_status="SUCCESS", last_successful_synced_at=first)
        for number in range(3):
            GitHubWorkflowRun.objects.create(project=self.project, run_id=number, status="completed",
                conclusion="failure", ended_at=first-timedelta(minutes=1))
        recompute(self.project.pk, now=first)
        alert = EngineeringAlert.objects.get(project=self.project, type="CI_FAILURE_RATE", status="OPEN")
        self.assertEqual(alert.last_seen, first)
        GitHubWorkflowRun.objects.filter(project=self.project, run_id__in=[0, 1]).update(conclusion="cancelled")
        snapshot, _ = recompute(self.project.pk, now=now)
        alert.refresh_from_db()
        self.assertEqual(alert.status, "OPEN")
        self.assertEqual(alert.last_seen, first)
        self.assertLess(alert.last_seen, snapshot.computed_at)
        self.assertEqual(snapshot.reasons["detector_availability"]["ci_failure_rate"], "INSUFFICIENT_CI_SAMPLE")
        response = self.client.get(f"/api/projects/{self.project.pk}/recommendations/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([entry for entry in response.data["limitations"] if entry["code"] == "DETECTOR_UNAVAILABLE"],
            [{"code": "DETECTOR_UNAVAILABLE", "reason": "DETECTOR_NOT_EVALUATED", "kind": "CI_FAILURE_RATE"}])
        self.assertNotIn("INVESTIGATE_CI_FAILURES", [entry["rule_id"] for entry in response.data["recommendations"]])

    def test_detector_unavailable_is_bounded_deduplicated_and_task_independent(self):
        HealthSnapshot.objects.create(project=self.project, computed_at=NOW, hour_bucket=NOW,
            reasons={"detector_availability": {"ci_failure_rate": "INSUFFICIENT_CI_SAMPLE", "task_deadline": "AVAILABLE"}})
        GitHubConnection.objects.create(project=self.project, owner="a", repo="b", last_sync_status="SUCCESS", last_successful_synced_at=NOW)
        task = Task.objects.create(project=self.project, title="x", due_date=NOW.date())
        for fingerprint in ("ci-1", "ci-2"):
            EngineeringAlert.objects.create(project=self.project, type="CI_FAILURE_RATE", severity="HIGH", fingerprint=fingerprint,
                message="private", metadata={}, first_seen=NOW, last_seen=NOW)
        EngineeringAlert.objects.create(project=self.project, type="TASK_DEADLINE", severity="MEDIUM", fingerprint="task",
            message="private", metadata={"task_id": str(task.pk)}, first_seen=NOW, last_seen=NOW)
        result = recommendations(self.project.pk, NOW)
        self.assertEqual(result["limitations"], [{"code": "DETECTOR_UNAVAILABLE", "reason": "DETECTOR_NOT_EVALUATED", "kind": "CI_FAILURE_RATE"}])
        self.assertEqual([item["rule_id"] for item in result["recommendations"]], ["REVIEW_UPCOMING_DEADLINES"])
        self.assertEqual(result["recommendations"][0]["evidence"], {"alert_count": 1})
        self.assertEqual(result["recommendations"][0]["related"], [{"task_id": str(task.pk), "task_number": task.number}])

    def test_unknown_alert_kind_is_not_exposed(self):
        HealthSnapshot.objects.create(project=self.project, computed_at=NOW, hour_bucket=NOW)
        EngineeringAlert.objects.create(project=self.project, type="UNTRUSTED", severity="HIGH", fingerprint="unknown",
            message="private", metadata={}, first_seen=NOW, last_seen=NOW)
        result = recommendations(self.project.pk, NOW)
        self.assertIn({"code": "DETECTOR_UNAVAILABLE", "reason": "DETECTOR_NOT_EVALUATED"}, result["limitations"])
        self.assertNotIn("UNTRUSTED", str(result))

    def test_week_boundaries_and_never_synced(self):
        result = weekly_trends(self.project.pk, NOW)
        self.assertEqual(len(result["buckets"]), 8)
        self.assertEqual(result["buckets"][-1]["start"], datetime(2026, 1, 5, tzinfo=timezone.utc))
        self.assertTrue(result["buckets"][-1]["partial"])
        self.assertIsNone(result["buckets"][-1]["prs_opened"])
        self.assertEqual(result["buckets"][-1]["task_completions"], 0)

    def test_ci_classification(self):
        GitHubConnection.objects.create(project=self.project, owner="a", repo="b", last_successful_synced_at=NOW, last_sync_status="PARTIAL")
        for index, conclusion in enumerate(("success", "failure", "neutral", "cancelled")):
            GitHubWorkflowRun.objects.create(project=self.project, run_id=index, status="completed", conclusion=conclusion, ended_at=NOW)
        result = weekly_trends(self.project.pk, NOW)
        self.assertTrue(result["github_data_fresh"])
        self.assertEqual(result["buckets"][-1]["ci"]["eligible"], 3)
        self.assertEqual(result["buckets"][-1]["ci"]["failed"], 1)

    def test_rule_order_and_limit(self):
        context = {"snapshot_fresh": True, "computed_at": NOW, "data_synced_at": NOW, "github_data_fresh": True, "last_sync_status": "FAILED", "connected": True}
        alerts = [{"type": kind, "severity": severity} for kind, severity in [("CI_FAILURE_RATE", "HIGH"), ("TASK_DEADLINE", "HIGH"), ("PR_REVIEW_DELAY", "MEDIUM"), ("TASK_DEADLINE", "MEDIUM"), ("INACTIVITY", "MEDIUM")]]
        signal = {"available": True, "score": 50, "evidence": {"current_count": 1, "previous_weekly_average": 4}}
        result = evaluate_recommendations(alerts, signal, context, NOW)
        self.assertEqual(len(result), 6)
        self.assertEqual(result[0]["priority"], "HIGH")

    def test_endpoints_authorize_before_service(self):
        stranger = User.objects.create_user(email="stranger@example.com", password="password123")
        self.client.force_authenticate(stranger)
        with patch("github_sync.trends.weekly_trends") as service:
            response = self.client.get(f"/api/projects/{self.project.pk}/trends/")
        self.assertEqual(response.status_code, 404)
        service.assert_not_called()
        self.assertEqual(self.client.get(f"/api/projects/{self.project.pk}/recommendations/").status_code, 404)

    def test_reopened_task_no_completion(self):
        task = Task.objects.create(project=self.project, title="t", status="DONE")
        task.status = "TODO"
        task.save()
        self.assertFalse(any(bucket["task_completions"] for bucket in weekly_trends(self.project.pk, NOW)["buckets"]))

    def test_current_deadline_reclassified_and_invalid_tasks_excluded(self):
        now = datetime(2026, 1, 7, 0, 30, tzinfo=timezone.utc)
        snapshot_time = now - timedelta(hours=1)
        HealthSnapshot.objects.create(project=self.project, computed_at=snapshot_time, hour_bucket=snapshot_time.replace(minute=0), reasons={"detector_availability": {"task_deadline": "AVAILABLE"}})
        task = Task.objects.create(project=self.project, title="x", due_date=now.date()-timedelta(days=1))
        EngineeringAlert.objects.create(project=self.project, type="TASK_DEADLINE", severity="MEDIUM", fingerprint="task", message="x", metadata={"task_id": str(task.pk)}, first_seen=snapshot_time, last_seen=snapshot_time)
        result = recommendations(self.project.pk, now)
        self.assertEqual(result["recommendations"][0]["rule_id"], "PRIORITIZE_OVERDUE_TASKS")
        task.due_date = now.date()+timedelta(days=30)
        task.save()
        self.assertNotIn("PRIORITIZE_OVERDUE_TASKS", [r["rule_id"] for r in recommendations(self.project.pk, now)["recommendations"]])
        task.status = "DONE"
        task.save()
        self.assertNotIn("REVIEW_UPCOMING_DEADLINES", [r["rule_id"] for r in recommendations(self.project.pk, now)["recommendations"]])
        task.delete()
        self.assertNotIn("PRIORITIZE_OVERDUE_TASKS", [r["rule_id"] for r in recommendations(self.project.pk, now)["recommendations"]])

    def test_foreign_task_and_pr_do_not_leak(self):
        HealthSnapshot.objects.create(project=self.project, computed_at=NOW, hour_bucket=NOW, reasons={"detector_availability": {"task_deadline": "AVAILABLE", "pr_review_delay": "AVAILABLE"}})
        GitHubConnection.objects.create(project=self.project, owner="a", repo="b", last_sync_status="SUCCESS", last_successful_synced_at=NOW)
        other = Project.objects.create(name="other", workspace=self.project.workspace)
        task = Task.objects.create(project=other, title="secret", due_date=NOW.date())
        local = Task.objects.create(project=self.project, title="local", due_date=NOW.date())
        EngineeringAlert.objects.create(project=self.project, type="TASK_DEADLINE", severity="MEDIUM", fingerprint="local", message="x", metadata={"task_id": str(local.pk)}, first_seen=NOW, last_seen=NOW)
        EngineeringAlert.objects.create(project=self.project, type="TASK_DEADLINE", severity="MEDIUM", fingerprint="foreign", message="x", metadata={"task_id": str(task.pk)}, first_seen=NOW, last_seen=NOW)
        result = recommendations(self.project.pk, NOW)
        self.assertNotIn(str(task.pk), str(result))
        self.assertEqual(result["recommendations"][0]["evidence"]["alert_count"], 1)
        self.assertEqual(result["recommendations"][0]["related"], [{"task_id": str(local.pk), "task_number": local.number}])

    def test_partial_sync_after_snapshot_suppresses_github(self):
        HealthSnapshot.objects.create(project=self.project, computed_at=NOW, hour_bucket=NOW, reasons={"detector_availability": {"ci_failure_rate": "AVAILABLE", "task_deadline": "AVAILABLE"}})
        GitHubConnection.objects.create(project=self.project, owner="a", repo="b", last_sync_status="PARTIAL", last_synced_at=NOW+timedelta(minutes=1), last_successful_synced_at=NOW)
        task = Task.objects.create(project=self.project, title="x", due_date=NOW.date())
        for kind, severity, fingerprint, meta in [("CI_FAILURE_RATE", "HIGH", "ci", {}), ("TASK_DEADLINE", "MEDIUM", "task", {"task_id": str(task.pk)})]:
            EngineeringAlert.objects.create(project=self.project, type=kind, severity=severity, fingerprint=fingerprint, message="x", metadata=meta, first_seen=NOW, last_seen=NOW)
        result = recommendations(self.project.pk, NOW+timedelta(minutes=2))
        self.assertIn({"code": "STALE_GITHUB_EVIDENCE", "reason": "SNAPSHOT_BEFORE_LATEST_SYNC"}, result["limitations"])
        rules = [r["rule_id"] for r in result["recommendations"]]
        self.assertNotIn("INVESTIGATE_CI_FAILURES", rules)
        self.assertIn("REVIEW_UPCOMING_DEADLINES", rules)

    def test_recommendations_never_refresh_when_snapshot_missing_stale_or_fresh(self):
        now = django_timezone.now()
        path = f"/api/projects/{self.project.pk}/recommendations/"
        with patch("github_sync.health_views.recompute", side_effect=AssertionError), patch("github_sync.health_views.refresh_snapshot", side_effect=AssertionError):
            before = (list(Task.objects.values_list("id", "updated_at")), list(EngineeringAlert.objects.values_list("id", "updated_at")), list(HealthSnapshot.objects.values_list("id", "updated_at")))
            response = self.client.get(path)
            self.assertEqual(response.data["limitations"], [{"code": "SNAPSHOT_MISSING_OR_STALE"}])
            self.assertEqual(before, (list(Task.objects.values_list("id", "updated_at")), list(EngineeringAlert.objects.values_list("id", "updated_at")), list(HealthSnapshot.objects.values_list("id", "updated_at"))))
            HealthSnapshot.objects.create(project=self.project, computed_at=now-timedelta(hours=2), hour_bucket=now.replace(minute=0, second=0, microsecond=0))
            before = list(HealthSnapshot.objects.values_list("id", "updated_at"))
            response = self.client.get(path)
            self.assertEqual(response.data["recommendations"], [])
            self.assertEqual(response.data["availability"], "RECOMMENDATIONS_UNAVAILABLE")
            self.assertEqual(response.data["limitations"], [{"code": "SNAPSHOT_MISSING_OR_STALE"}])
            self.assertEqual(before, list(HealthSnapshot.objects.values_list("id", "updated_at")))
            HealthSnapshot.objects.filter(project=self.project).update(computed_at=now)
            before = (list(Task.objects.values_list("id", "updated_at")), list(EngineeringAlert.objects.values_list("id", "updated_at")), list(HealthSnapshot.objects.values_list("id", "updated_at")))
            self.assertEqual(self.client.get(path).status_code, 200)
            self.assertEqual(before, (list(Task.objects.values_list("id", "updated_at")), list(EngineeringAlert.objects.values_list("id", "updated_at")), list(HealthSnapshot.objects.values_list("id", "updated_at"))))

    def test_query_count_constant_for_alerts(self):
        HealthSnapshot.objects.create(project=self.project, computed_at=NOW, hour_bucket=NOW, reasons={"detector_availability": {"task_deadline": "AVAILABLE"}})
        tasks = [Task.objects.create(project=self.project, title="x", due_date=NOW.date()) for _ in range(30)]
        for task in tasks[:2]:
            EngineeringAlert.objects.create(project=self.project, type="TASK_DEADLINE", severity="MEDIUM", fingerprint=str(task.pk), message="x", metadata={"task_id": str(task.pk)}, first_seen=NOW, last_seen=NOW)
        with CaptureQueriesContext(connection) as small:
            recommendations(self.project.pk, NOW)
        for task in tasks[2:]:
            EngineeringAlert.objects.create(project=self.project, type="TASK_DEADLINE", severity="MEDIUM", fingerprint=str(task.pk), message="x", metadata={"task_id": str(task.pk)}, first_seen=NOW, last_seen=NOW)
        with CaptureQueriesContext(connection) as large:
            result = recommendations(self.project.pk, NOW)
        print(f"RECOMMENDATION_QUERIES 2={len(small)} 30={len(large)}")
        self.assertEqual(len(small), len(large))
        self.assertLessEqual(len(result["recommendations"][0]["related"]), 3)

    def test_refresh_failure_parity(self):
        for endpoint in ("health",):
            with patch("github_sync.health_views.recompute", side_effect=ValueError("secret")):
                with self.assertLogs("github_sync.health_views", level="ERROR") as logs:
                    response = self.client.get(f"/api/projects/{self.project.pk}/{endpoint}/")
                self.assertEqual(response.status_code, 503)
                self.assertNotIn("secret", str(logs.output))
        now = django_timezone.now()
        HealthSnapshot.objects.create(project=self.project, computed_at=now-timedelta(hours=2), hour_bucket=now.replace(minute=0, second=0, microsecond=0)-timedelta(hours=2))
        for endpoint in ("health",):
            with patch("github_sync.health_views.recompute", side_effect=ValueError("secret")):
                with self.assertLogs("github_sync.health_views", level="ERROR"):
                    response = self.client.get(f"/api/projects/{self.project.pk}/{endpoint}/")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["recompute_status"], "unavailable")

    def test_roles_authorization_and_unsupported_parameters(self):
        now = django_timezone.now()
        HealthSnapshot.objects.create(project=self.project, computed_at=now, hour_bucket=now.replace(minute=0, second=0, microsecond=0))
        for role in ("OWNER", "ADMIN", "MEMBER", "VIEWER"):
            user = self.user if role == "OWNER" else User.objects.create_user(email=f"{role}@test.com", password="password123")
            if role != "OWNER": WorkspaceMembership.objects.create(workspace=self.project.workspace, user=user, role=role)
            self.client.force_authenticate(user)
            for endpoint in ("trends", "recommendations"):
                self.assertEqual(self.client.get(f"/api/projects/{self.project.pk}/{endpoint}/").status_code, 200)
                self.assertEqual(self.client.get(f"/api/projects/{self.project.pk}/{endpoint}/?order=x").status_code, 400)
        outsider = User.objects.create_user(email="outsider2@test.com", password="password123")
        self.client.force_authenticate(outsider)
        with patch("github_sync.health_views.refresh_snapshot") as refresh:
            for endpoint in ("trends", "recommendations"):
                self.assertEqual(self.client.get(f"/api/projects/{self.project.pk}/{endpoint}/").status_code, 404)
            refresh.assert_not_called()
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(f"/api/projects/{self.project.pk}/trends/").status_code, 401)
        self.assertEqual(self.client.get(f"/api/projects/{self.project.pk}/recommendations/").status_code, 401)

    def test_pr_reviewed_closed_and_foreign_are_excluded(self):
        HealthSnapshot.objects.create(project=self.project, computed_at=NOW, hour_bucket=NOW, reasons={"detector_availability": {"pr_review_delay": "AVAILABLE"}})
        GitHubConnection.objects.create(project=self.project, owner="a", repo="b", last_sync_status="SUCCESS", last_successful_synced_at=NOW)
        other = Project.objects.create(name="other", workspace=self.project.workspace)
        pr = GitHubPullRequest.objects.create(project=self.project, number=1, title="x", state="open", created_at=NOW-timedelta(days=5), review_checked_at=NOW)
        GitHubPullRequest.objects.create(project=other, number=2, title="private", state="open", created_at=NOW-timedelta(days=5), review_checked_at=NOW)
        for number in (1, 2):
            EngineeringAlert.objects.create(project=self.project, type="PR_REVIEW_DELAY", severity="MEDIUM", fingerprint=f"pr:{number}", message="x", metadata={"pr_number": number}, first_seen=NOW, last_seen=NOW)
        result = recommendations(self.project.pk, NOW)["recommendations"]
        self.assertEqual(result[0]["evidence"]["alert_count"], 1)
        self.assertEqual(result[0]["related"], [{"pr_id": str(pr.pk), "pr_number": 1}])
        pr.first_review_at = NOW
        pr.save()
        self.assertEqual(recommendations(self.project.pk, NOW)["recommendations"], [])
        pr.first_review_at = None
        pr.state = "closed"
        pr.save()
        self.assertEqual(recommendations(self.project.pk, NOW)["recommendations"], [])

    def test_failed_sync_preserves_task_recommendations(self):
        HealthSnapshot.objects.create(project=self.project, computed_at=NOW, hour_bucket=NOW, reasons={"detector_availability": {"task_deadline": "AVAILABLE", "ci_failure_rate": "AVAILABLE"}})
        GitHubConnection.objects.create(project=self.project, owner="a", repo="b", last_sync_status="FAILED", last_successful_synced_at=NOW)
        task = Task.objects.create(project=self.project, title="x", due_date=NOW.date())
        for kind, severity, fingerprint, meta in [("CI_FAILURE_RATE", "HIGH", "ci", {}), ("TASK_DEADLINE", "MEDIUM", "task", {"task_id": str(task.pk)})]:
            EngineeringAlert.objects.create(project=self.project, type=kind, severity=severity, fingerprint=fingerprint, message="x", metadata=meta, first_seen=NOW, last_seen=NOW)
        result = recommendations(self.project.pk, NOW)
        rules = [item["rule_id"] for item in result["recommendations"]]
        self.assertIn({"code": "STALE_GITHUB_EVIDENCE", "reason": "LATEST_SYNC_FAILED"}, result["limitations"])
        self.assertIn("REVIEW_UPCOMING_DEADLINES", rules)
        self.assertNotIn("INVESTIGATE_CI_FAILURES", rules)

    def assert_limitation_reason(self, changes, reason):
        HealthSnapshot.objects.create(project=self.project, computed_at=NOW, hour_bucket=NOW)
        conn = GitHubConnection.objects.create(project=self.project, owner="a", repo="b", last_sync_status="SUCCESS", last_successful_synced_at=NOW)
        GitHubConnection.objects.filter(pk=conn.pk).update(**changes)
        result = recommendations(self.project.pk, NOW+timedelta(minutes=2))
        self.assertIn({"code": "STALE_GITHUB_EVIDENCE", "reason": reason}, result["limitations"])

    def test_stale_github_limitation(self):
        self.assert_limitation_reason({"last_successful_synced_at": NOW-timedelta(days=2)}, "GITHUB_DATA_STALE")

    def test_failed_sync_limitation(self):
        self.assert_limitation_reason({"last_sync_status": "FAILED"}, "LATEST_SYNC_FAILED")

    def test_running_sync_limitation(self):
        self.assert_limitation_reason({"last_sync_status": "RUNNING"}, "SYNC_IN_PROGRESS")

    def test_snapshot_before_sync_limitation(self):
        self.assert_limitation_reason({"last_sync_status": "PARTIAL", "last_synced_at": NOW+timedelta(minutes=1)}, "SNAPSHOT_BEFORE_LATEST_SYNC")

    def test_evidence_change_suppresses_github_metrics_and_preserves_tasks(self):
        from .evidence import connection_evidence
        conn = GitHubConnection.objects.create(project=self.project, owner="a", repo="b", last_sync_status="SUCCESS", last_successful_synced_at=NOW)
        HealthSnapshot.objects.create(project=self.project, computed_at=NOW, hour_bucket=NOW, reasons={"detector_availability": {"task_deadline": "AVAILABLE", "ci_failure_rate": "AVAILABLE"}})
        task = Task.objects.create(project=self.project, title="x", due_date=NOW.date())
        for kind, severity, fingerprint, meta in [("CI_FAILURE_RATE", "HIGH", "ci", {}), ("TASK_DEADLINE", "MEDIUM", "task", {"task_id": str(task.pk)})]:
            EngineeringAlert.objects.create(project=self.project, type=kind, severity=severity, fingerprint=fingerprint, message="x", metadata=meta, first_seen=NOW, last_seen=NOW)
        def read_then_change(project_id):
            result = connection_evidence(project_id)
            GitHubConnection.objects.filter(pk=conn.pk).update(repo="changed")
            return result
        with patch("github_sync.recommendations.connection_evidence", side_effect=read_then_change):
            result = recommendations(self.project.pk, NOW)
        self.assertIn({"code": "STALE_GITHUB_EVIDENCE", "reason": "EVIDENCE_CHANGED_DURING_READ"}, result["limitations"])
        rules = [r["rule_id"] for r in result["recommendations"]]
        self.assertIn("REVIEW_UPCOMING_DEADLINES", rules)
        self.assertNotIn("INVESTIGATE_CI_FAILURES", rules)
        GitHubConnection.objects.filter(pk=conn.pk).update(repo="b")
        with patch("github_sync.trends.connection_evidence", side_effect=read_then_change):
            result = weekly_trends(self.project.pk, NOW)
        self.assertIn({"code": "STALE_GITHUB_EVIDENCE", "reason": "EVIDENCE_CHANGED_DURING_READ"}, result["limitations"])
        self.assertIsNone(result["buckets"][-1]["prs_opened"])

    def test_malformed_metadata_is_ignored(self):
        HealthSnapshot.objects.create(project=self.project, computed_at=NOW, hour_bucket=NOW, reasons={"detector_availability": {"task_deadline": "AVAILABLE", "pr_review_delay": "AVAILABLE"}})
        GitHubConnection.objects.create(project=self.project, owner="a", repo="b", last_sync_status="SUCCESS", last_successful_synced_at=NOW)
        for index, value in enumerate(([], {}, True, "bad-uuid", -1, 10**30)):
            for kind, field in (("TASK_DEADLINE", "task_id"), ("PR_REVIEW_DELAY", "pr_number")):
                EngineeringAlert.objects.create(project=self.project, type=kind, severity="MEDIUM", fingerprint=f"{kind}:{index}", message="x", metadata={field: value}, first_seen=NOW, last_seen=NOW)
        with patch("github_sync.health_views.timezone.now", return_value=NOW):
            response = self.client.get(f"/api/projects/{self.project.pk}/recommendations/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["recommendations"], [])

    def test_same_pr_number_is_scoped_to_project(self):
        HealthSnapshot.objects.create(project=self.project, computed_at=NOW, hour_bucket=NOW, reasons={"detector_availability": {"pr_review_delay": "AVAILABLE"}})
        GitHubConnection.objects.create(project=self.project, owner="a", repo="b", last_sync_status="SUCCESS", last_successful_synced_at=NOW)
        other = Project.objects.create(name="other", workspace=self.project.workspace)
        local = GitHubPullRequest.objects.create(project=self.project, number=4, title="x", state="open", created_at=NOW-timedelta(days=5), review_checked_at=NOW)
        GitHubPullRequest.objects.create(project=other, number=4, title="secret", state="closed", created_at=NOW-timedelta(days=5))
        EngineeringAlert.objects.create(project=self.project, type="PR_REVIEW_DELAY", severity="MEDIUM", fingerprint="pr:4", message="x", metadata={"pr_number": 4}, first_seen=NOW, last_seen=NOW)
        item = recommendations(self.project.pk, NOW)["recommendations"][0]
        self.assertEqual(item["evidence"]["alert_count"], 1)
        self.assertEqual(item["related"], [{"pr_id": str(local.pk), "pr_number": 4}])

    def test_endpoints_read_only_without_external_calls(self):
        now = django_timezone.now()
        HealthSnapshot.objects.create(project=self.project, computed_at=now, hour_bucket=now.replace(minute=0, second=0, microsecond=0))
        task = Task.objects.create(project=self.project, title="x")
        before = (list(Task.objects.values_list("id", "updated_at")), list(EngineeringAlert.objects.values_list("id", "updated_at")), list(HealthSnapshot.objects.values_list("id", "updated_at")), Notification.objects.count())
        with patch("github_sync.sync.GitHubClient", side_effect=AssertionError("network")), patch("httpx.Client", side_effect=AssertionError("network")):
            for endpoint in ("trends", "recommendations"):
                self.assertEqual(self.client.get(f"/api/projects/{self.project.pk}/{endpoint}/").status_code, 200)
        after = (list(Task.objects.values_list("id", "updated_at")), list(EngineeringAlert.objects.values_list("id", "updated_at")), list(HealthSnapshot.objects.values_list("id", "updated_at")), Notification.objects.count())
        self.assertEqual(before, after)
        self.assertIsNotNone(task.pk)

    def test_trend_boundaries_sources_and_sample_sizes(self):
        GitHubConnection.objects.create(project=self.project, owner="a", repo="b", last_successful_synced_at=NOW, last_sync_status="SUCCESS")
        task = Task.objects.create(project=self.project, title="x", status="DONE")
        Task.objects.filter(pk=task.pk).update(completed_at=datetime(2026, 1, 4, 23, 59, 59, tzinfo=timezone.utc))
        task2 = Task.objects.create(project=self.project, title="y", status="DONE")
        Task.objects.filter(pk=task2.pk).update(completed_at=datetime(2026, 1, 5, tzinfo=timezone.utc))
        pr = GitHubPullRequest.objects.create(project=self.project, number=1, title="x", state="closed", created_at=datetime(2025, 12, 30, tzinfo=timezone.utc), merged_at=datetime(2026, 1, 5, tzinfo=timezone.utc))
        TaskGitHubLink.objects.create(task=task, pull_request=pr)
        GitHubPullRequest.objects.create(project=self.project, number=2, title="x", state="closed", created_at=NOW)
        GitHubPullRequest.objects.create(project=self.project, number=3, title="x", state="open", created_at=NOW+timedelta(days=1))
        for index, (week, conclusion) in enumerate([(1,"success"), (2,"failure"), (2,"failure"), (3,"success"), (3,"success"), (3,"success"), (4,"failure"), (4,"failure"), (4,"failure"), (4,"cancelled")]):
            GitHubWorkflowRun.objects.create(project=self.project, run_id=index, status="completed", conclusion=conclusion, ended_at=NOW-timedelta(weeks=week))
        data = weekly_trends(self.project.pk, NOW)
        buckets = data["buckets"]
        self.assertEqual(len(buckets), 8)
        self.assertTrue(all(b["start"].weekday() == 0 and b["start"].hour == 0 for b in buckets))
        self.assertEqual(buckets[-2]["end_exclusive"], buckets[-1]["start"])
        self.assertEqual((buckets[-2]["task_completions"], buckets[-1]["task_completions"]), (1, 1))
        self.assertEqual((buckets[-2]["prs_opened"], buckets[-1]["prs_merged"]), (1, 1))
        self.assertEqual(buckets[-1]["prs_opened"], 1)
        self.assertTrue(buckets[-1]["partial"])
        self.assertEqual([buckets[-1-i]["ci"]["success_rate"] for i in range(5)], [None, None, None, 100, 0])
        self.assertEqual(buckets[-5]["ci"]["eligible"], 3)
        task2.refresh_from_db()
        task2.status = "TODO"
        task2.save()
        self.assertEqual(weekly_trends(self.project.pk, NOW)["buckets"][-1]["task_completions"], 0)
        GitHubConnection.objects.filter(project=self.project).delete()
        self.assertIsNone(weekly_trends(self.project.pk, NOW)["buckets"][-1]["prs_opened"])
        self.assertEqual(weekly_trends(self.project.pk, NOW)["buckets"][-1]["github_reason_code"], "GITHUB_DATA_UNAVAILABLE")

    def test_endpoint_queries_examples_and_determinism(self):
        now = django_timezone.now()
        HealthSnapshot.objects.create(project=self.project, computed_at=now, hour_bucket=now.replace(minute=0, second=0, microsecond=0), reasons={"detector_availability": {"task_deadline": "AVAILABLE"}})
        tasks = [Task.objects.create(project=self.project, title="x", due_date=now.date()) for _ in range(30)]
        def add_alert(task):
            EngineeringAlert.objects.create(project=self.project, type="TASK_DEADLINE", severity="MEDIUM", fingerprint=str(task.pk), message="x", metadata={"task_id": str(task.pk)}, first_seen=now, last_seen=now)
        for task in tasks[:3]: add_alert(task)
        completed = [Task.objects.create(project=self.project, title="completed", status="DONE") for _ in range(3)]
        Task.objects.filter(id__in=[task.id for task in completed]).update(completed_at=now)
        cache.clear()
        connection.queries_log.clear()
        with CaptureQueriesContext(connection) as small_trends:
            trends = self.client.get(f"/api/projects/{self.project.pk}/trends/")
        self.assertEqual(trends.status_code, 200)
        small_trends_count = len(small_trends.captured_queries)
        cache.clear()
        connection.queries_log.clear()
        with CaptureQueriesContext(connection) as small_recs:
            recs = self.client.get(f"/api/projects/{self.project.pk}/recommendations/")
        self.assertEqual(recs.status_code, 200)
        small_recs_count = len(small_recs.captured_queries)
        for task in tasks[3:]: add_alert(task)
        completed_more = [Task.objects.create(project=self.project, title="completed", status="DONE") for _ in range(27)]
        Task.objects.filter(id__in=[task.id for task in completed_more]).update(completed_at=now)
        cache.clear()
        connection.queries_log.clear()
        with CaptureQueriesContext(connection) as large_trends:
            large_trends_response = self.client.get(f"/api/projects/{self.project.pk}/trends/")
        self.assertEqual(large_trends_response.status_code, 200)
        large_trends_count = len(large_trends.captured_queries)
        cache.clear()
        connection.queries_log.clear()
        with CaptureQueriesContext(connection) as large_recs:
            large = self.client.get(f"/api/projects/{self.project.pk}/recommendations/")
        self.assertEqual(large.status_code, 200)
        large_recs_count = len(large_recs.captured_queries)
        cache.clear()
        again = self.client.get(f"/api/projects/{self.project.pk}/recommendations/")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(trends.data["buckets"][-1]["task_completions"], 3)
        self.assertEqual(large_trends_response.data["buckets"][-1]["task_completions"], 30)
        self.assertEqual(recs.data["recommendations"][0]["evidence"]["alert_count"], 3)
        self.assertEqual(large.data["recommendations"][0]["evidence"]["alert_count"], 30)
        self.assertEqual(large.data["recommendations"], again.data["recommendations"])
        self.assertLessEqual(len(large.data["recommendations"]), 6)
        self.assertTrue(all(len(item["related"]) <= 3 for item in large.data["recommendations"]))
        for count in (small_trends_count, large_trends_count, small_recs_count, large_recs_count):
            self.assertGreater(count, 0)
        self.assertLessEqual(large_trends_count - small_trends_count, 3)
        self.assertLessEqual(large_recs_count - small_recs_count, 3)
        print(f"ENDPOINT_QUERIES trends={small_trends_count}/{large_trends_count} recommendations={small_recs_count}/{large_recs_count}")
        print("TRENDS_SAMPLE", trends.rendered_content.decode())
        import json
        example = json.loads(recs.rendered_content)
        for item in example["recommendations"]:
            for related in item["related"]:
                if "task_id" in related:
                    related["task_id"] = "<redacted>"
        print("RECOMMENDATIONS_SAMPLE", json.dumps(example))
