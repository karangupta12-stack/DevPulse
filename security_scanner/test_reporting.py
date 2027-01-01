import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connections, transaction
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from notifications.models import Notification
from search.models import SearchOutboxEvent
from users.models import User
from workspaces.models import Project, Task, Workspace, WorkspaceMembership
from .models import Finding, Scan, ScanPermit, TaskLink


class Fixture:
    def setUp(self):
        cache.clear()
        self.users = {role: User.objects.create_user(email=f"{role}@example.test", name=role)
                      for role in ("OWNER", "ADMIN", "MEMBER", "VIEWER", "OUTSIDE")}
        self.workspace = Workspace.objects.create(name="Test", owner=self.users["OWNER"])
        for role in ("ADMIN", "MEMBER", "VIEWER"):
            WorkspaceMembership.objects.create(workspace=self.workspace, role=role, user=self.users[role])
        self.project = Project.objects.create(workspace=self.workspace, name="First")
        self.other = Project.objects.create(workspace=self.workspace, name="Other")
        self.url = f"/api/projects/{self.project.pk}/security-scans/"
        self.client = APIClient()
        self.auth("MEMBER")
        self.initial = self.scan('password = "PRIVATE_marker"\neval(payload)')
        self.item = self.url + self.initial["id"] + "/"
        self.first, self.second = self.initial["findings"]
        self.task = self.item + "findings/" + self.first["id"] + "/task/"
        self.rescan = self.item + "rescan/"

    def scan(self, code, url=None):
        response = self.client.post(url or self.url, {"code": code}, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def auth(self, role):
        self.client.force_authenticate(self.users.get(role))


class ReportingTests(Fixture, TestCase):
    def test_export_roles_and_project_scope(self):
        for kind in ("pdf", "markdown"):
            path = self.item + f"export/{kind}/"
            for role, status in (("", 401), ("OUTSIDE", 404), ("VIEWER", 200),
                                 ("MEMBER", 200), ("ADMIN", 200), ("OWNER", 200)):
                self.auth(role)
                self.assertEqual(self.client.get(path).status_code, status)
            self.assertEqual(self.client.get(path.replace(str(self.project.pk), str(self.other.pk))).status_code, 404)

    def test_export_sanitized_catalog_and_headers(self):
        marker = '<script>PRIVATE_marker</script>![x](https://example.test/)'
        Finding.objects.update(snippet=marker, explanation=marker, fix=marker, category=marker)
        for kind, mime, ext in (("pdf", "application/pdf", "pdf"), ("markdown", "text/markdown", "md")):
            response = self.client.get(self.item + f"export/{kind}/", HTTP_ACCEPT=mime)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Disposition"], f'attachment; filename="scan-{self.initial["id"]}.{ext}"')
            self.assertTrue(response["Content-Type"].startswith(mime))
            self.assertIn("no-store", response["Cache-Control"])
            for value in (b"PRIVATE_marker", b"example.test", b"<script>", b"/JavaScript", b"/URI"):
                self.assertNotIn(value, response.content)
            for value in (b"HIGH 2", b"CWE-798", b"A07:2021", b"Suggested fix", b"redacted", b"PY-EXEC"):
                self.assertIn(value, response.content)

    def test_multipage_pdf_offsets_and_limits(self):
        report = self.scan("eval(x)\n" * 101)
        url = self.url + report["id"] + "/export/pdf/"
        data = self.client.get(url).content
        self.assertTrue(data.startswith(b"%PDF-1.4"))
        self.assertIn(b"Truncated report", data)
        self.assertIn(b"100. Unsafe code execution", data)
        self.assertGreater(data.count(b"/Type /Page "), 1)
        offset = int(re.search(rb"startxref\n(\d+)\n%%EOF", data)[1])
        self.assertEqual(data[offset:offset+4], b"xref")
        for index, position in enumerate(re.findall(rb"(\d{10}) 00000 n", data[offset:]), 1):
            self.assertTrue(data[int(position):].startswith(f"{index} 0 obj".encode()))
        with patch("security_scanner.exports.MAX_EXPORT", 50):
            self.assertEqual(self.client.get(url).status_code, 400)

    def test_shared_read_throttle(self):
        for _ in range(60):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.get(self.item + "export/pdf/").status_code, 429)

    def test_task_permissions_and_scope(self):
        for role, expected in (("OUTSIDE", 404), ("VIEWER", 403)):
            self.auth(role)
            for path in (self.task, self.rescan):
                self.assertEqual(self.client.post(path, {"code": "pass"}, format="json").status_code, expected)
        self.auth("ADMIN")
        for path in (self.task, self.rescan):
            foreign = path.replace(str(self.project.pk), str(self.other.pk))
            self.assertEqual(self.client.post(foreign, {"code": "pass"}, format="json").status_code, 404)
        self.assertEqual(self.client.post(self.task, {"assignee": str(self.users["VIEWER"].pk)}, format="json").status_code, 400)
        self.assertFalse(Task.objects.exists())
        self.assertEqual(self.client.post(self.task).status_code, 201)

    def test_task_number_notification_status_and_preservation(self):
        Task.objects.create(project=self.project, title="Earlier")
        response = self.client.post(self.task, {"assignee": str(self.users["ADMIN"].pk)}, format="json")
        self.assertEqual(response.status_code, 201)
        task = Task.objects.get(pk=response.json()["id"])
        self.assertEqual(task.number, 2)
        self.assertTrue(Notification.objects.filter(recipient=self.users["ADMIN"], target_id=task.pk).exists())
        self.assertTrue(SearchOutboxEvent.objects.filter(document_id=f"task__{task.pk}").exists())
        self.assertNotIn("PRIVATE_marker", task.description)
        self.assertEqual(self.client.post(self.task).status_code, 409)
        task.status = "IN_PROGRESS"
        task.save()
        self.assertEqual(self.client.get(self.item).json()["findings"][0]["task"]["status"], task.status)
        self.auth("OWNER")
        self.assertEqual(self.client.delete(self.item).status_code, 204)
        self.assertTrue(Task.objects.filter(pk=task.pk).exists())
        self.assertFalse(TaskLink.objects.exists())

    def test_database_rejects_foreign_links_and_moves(self):
        row = Finding.objects.get(pk=self.first["id"])
        other = Task.objects.create(project=self.other, title="Other")
        with self.assertRaises(IntegrityError), transaction.atomic():
            TaskLink.objects.create(task=other, remediation=row.remediation)
        self.assertEqual(self.client.post(self.task).status_code, 201)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Task.objects.filter(project=self.project).update(project=self.other)

    def test_rescan_shifted_lines_and_task_continuity(self):
        task = self.client.post(self.task).json()
        report = self.scan('\npassword = "different"\nDEBUG = True', self.rescan)
        comparison = report["comparison"]
        current = report["findings"]
        self.assertEqual(comparison["status"], "complete")
        self.assertEqual(comparison["persistent"], [])
        self.assertEqual(comparison["candidates"], [{"previous": self.first["id"], "current": current[0]["id"]}])
        self.assertEqual(current[0]["fingerprint"], self.first["fingerprint"])
        self.assertIsNone(current[0]["task"])
        self.assertEqual(comparison["new"], [current[1]["id"]])
        self.assertEqual(comparison["no_longer_detected"], [self.second["id"]])
        url = self.url + report["id"] + "/"
        confirm = url + "findings/" + current[0]["id"] + "/confirm/" + self.first["id"] + "/"
        self.assertEqual(self.client.post(confirm).json(), task)
        self.assertEqual(self.client.post(confirm).json(), task)
        self.assertEqual(self.client.post(url + "findings/" + current[0]["id"] + "/task/").status_code, 409)
        report["findings"][0]["task"] = task
        self.assertEqual(AuditLog.objects.filter(action="SECURITY_LINK_CONFIRMED").count(), 1)
        self.assertEqual(self.client.get(url).json(), report)
        self.auth("OWNER")
        self.assertEqual(self.client.delete(self.item).status_code, 204)
        self.assertEqual(self.client.get(url).json(), report)

    def test_same_rule_replacement_requires_confirmation_and_permissions(self):
        original_task = self.client.post(self.task).json()
        report = self.scan('password = "unrelated"\npass\n', self.rescan)
        finding = report["findings"][0]
        self.assertIsNone(finding["task"])
        self.assertEqual(report["comparison"]["persistent"], [])
        self.assertEqual(len(report["comparison"]["candidates"]), 1)
        url = self.url + report["id"] + "/findings/" + finding["id"] + "/confirm/" + self.first["id"] + "/"
        for role, status in (("VIEWER", 403), ("OUTSIDE", 404)):
            self.auth(role)
            self.assertEqual(self.client.post(url).status_code, status)
        self.auth("MEMBER")
        self.assertEqual(self.client.post(url.replace(str(self.project.pk), str(self.other.pk))).status_code, 404)
        self.assertEqual(self.client.post(url).json(), original_task)

    def test_confirmation_conflicting_existing_task_and_audit_rollback(self):
        self.client.post(self.task)
        report = self.scan('password = "new"', self.rescan)
        finding = report["findings"][0]
        base = self.url + report["id"] + "/findings/" + finding["id"] + "/"
        url = base + "confirm/" + self.first["id"] + "/"
        with patch("audit.services.AuditLog.objects.create", side_effect=IntegrityError("private")):
            self.assertEqual(self.client.post(url).status_code, 503)
        self.assertIsNone(self.client.get(self.url + report["id"] + "/").json()["findings"][0]["task"])
        self.assertEqual(self.client.post(base + "task/").status_code, 201)
        self.assertEqual(self.client.post(url).status_code, 409)

    def test_missing_finding_does_not_close_task(self):
        task = self.client.post(self.task).json()
        result = self.client.post(self.rescan, {"file": SimpleUploadedFile("fix.py", b"pass")})
        self.assertEqual(result.status_code, 201)
        self.assertEqual(len(result.json()["comparison"]["no_longer_detected"]), 2)
        self.assertEqual(Task.objects.get(pk=task["id"]).status, "TODO")
        self.assertEqual(Scan.objects.count(), 2)
        self.assertTrue(AuditLog.objects.filter(action="SECURITY_RESCAN", details={"target_id": self.initial["id"]}).exists())

    def test_ambiguous_and_incomplete_rescans(self):
        for code in ("eval(x)\neval(y)", "eval(x);eval(y)"):
            duplicate = self.scan(code)
            comparison = self.scan("pass", self.url + duplicate["id"] + "/rescan/")["comparison"]
            self.assertEqual(comparison["status"], "partial")
            self.assertTrue(comparison["ambiguous"])
            self.assertFalse(comparison["no_longer_detected"])
        self.assertEqual(self.scan("eval(x)\n" * 101, self.rescan)["comparison"], {"status": "incomplete"})
        Scan.objects.filter(pk=self.initial["id"]).update(ruleset="other")
        self.assertEqual(self.scan("pass", self.rescan)["comparison"], {"status": "incompatible"})

    def test_same_line_coalescing_cannot_hide_a_variant(self):
        old = self.scan("exec(x)")
        result = self.scan("eval(x); exec(x)", self.url + old["id"] + "/rescan/")
        self.assertEqual(result["comparison"]["status"], "partial")
        self.assertFalse(result["comparison"]["no_longer_detected"])

    def test_second_audit_failure_rolls_back_rescan(self):
        from audit.services import AuditUnavailable, record_audit

        def fail_rescan(**kwargs):
            if kwargs["action"] == "SECURITY_RESCAN":
                raise AuditUnavailable()
            return record_audit(**kwargs)

        with patch("security_scanner.views.record_audit", side_effect=fail_rescan):
            result = self.client.post(self.rescan, {"code": "eval(x)"}, format="json")
        self.assertEqual(result.status_code, 503)
        self.assertEqual(Scan.objects.count(), 1)
        self.assertEqual(AuditLog.objects.count(), 1)
        self.assertEqual(Finding.objects.count(), 2)

    def test_rescan_validation_and_admission(self):
        self.assertEqual(self.client.post(self.rescan, {"code": "if :"}, format="json").status_code, 400)
        ScanPermit.objects.create(user_id=self.users["MEMBER"].pk)
        self.assertEqual(self.client.post(self.rescan, {"code": "pass"}, format="json").status_code, 429)
        self.assertEqual(Scan.objects.count(), 1)

    def test_audit_failure_rolls_back_both_writes(self):
        with patch("audit.services.AuditLog.objects.create", side_effect=IntegrityError("private")):
            self.assertEqual(self.client.post(self.task, {"assignee": str(self.users["ADMIN"].pk)}, format="json").status_code, 503)
            self.assertEqual(self.client.post(self.rescan, {"code": "eval(x)"}, format="json").status_code, 503)
        self.project.refresh_from_db()
        self.assertEqual(self.project.last_task_number, 0)
        self.assertFalse(Task.objects.exists())
        self.assertFalse(TaskLink.objects.exists())
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(SearchOutboxEvent.objects.exists())
        self.assertEqual(Scan.objects.count(), 1)
        self.assertEqual(AuditLog.objects.count(), 1)


class RemediationRaceTests(Fixture, TransactionTestCase):
    def test_concurrent_confirmation_is_idempotent(self):
        task = self.client.post(self.task).json()
        report = self.scan('password = "new"', self.rescan)
        current = report["findings"][0]["id"]
        url = self.url + report["id"] + "/findings/" + current + "/confirm/" + self.first["id"] + "/"
        barrier = Barrier(2)

        def confirm(role):
            try:
                client = APIClient()
                client.force_authenticate(self.users[role])
                barrier.wait(timeout=10)
                response = client.post(url)
                return response.status_code, response.json()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(confirm, ("OWNER", "MEMBER")))
        self.assertEqual(responses, [(200, task), (200, task)])
        self.assertEqual(AuditLog.objects.filter(action="SECURITY_LINK_CONFIRMED").count(), 1)
        self.assertEqual(Task.objects.count(), 1)

    @patch("search.outbox._dispatch_event")
    def test_concurrent_duplicate_task(self, dispatch):
        barrier = Barrier(2)

        def post(role):
            try:
                client = APIClient()
                client.force_authenticate(self.users[role])
                barrier.wait(timeout=10)
                return client.post(self.task).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(post, ("OWNER", "MEMBER"))), [201, 409])
        self.assertEqual(Task.objects.count(), 1)
        self.assertEqual(TaskLink.objects.count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="SECURITY_TASK_CREATED").count(), 1)
        self.project.refresh_from_db()
        self.assertEqual(self.project.last_task_number, 1)
