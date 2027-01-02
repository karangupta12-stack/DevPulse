from unittest.mock import patch
from uuid import uuid4

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from audit.models import AuditLog
from audit.services import record_audit
from users.models import User
from workspaces.models import Project, Workspace, WorkspaceMembership

from .analyzer import AnalysisLimit, AnalyzerUnavailable
from .limits import MAX_BODY, MAX_BYTES, MAX_SCANS
from .models import Finding, Scan


class ScanApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.users = {role: User.objects.create_user(email=f"{role}@example.test", name=role)
                     for role in ("OWNER", "ADMIN", "MEMBER", "VIEWER", "OUTSIDER")}
        cls.owner = cls.users["OWNER"]
        cls.workspace = Workspace.objects.create(name="Team", owner=cls.owner)
        for role in ("ADMIN", "MEMBER", "VIEWER"):
            WorkspaceMembership.objects.create(workspace=cls.workspace, user=cls.users[role], role=role)
        cls.project = Project.objects.create(workspace=cls.workspace, name="A")
        cls.other = Project.objects.create(workspace=cls.workspace, name="B")
        cls.url = f"/api/projects/{cls.project.pk}/security-scans/"
        cls.other_url = f"/api/projects/{cls.other.pk}/security-scans/"

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def post(self, code="pass"):
        return self.client.post(self.url, {"code": code}, format="json")

    def upload(self, data, name="input.py"):
        return self.client.post(self.url, {"file": SimpleUploadedFile(name, data)}, format="multipart")

    def stub(self):
        return Scan(project=self.project, created_by=self.owner.pk, language="python",
                    source_bytes=4, finding_count=0)

    def test_role_matrix(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.post().status_code, 401)
        self.assertEqual(self.client.get(self.url).status_code, 401)
        for role in ("OWNER", "ADMIN", "MEMBER", "VIEWER"):
            self.client.force_authenticate(self.users[role])
            self.assertEqual(self.client.get(self.url).status_code, 200)
            created = self.post()
            if role == "VIEWER":
                self.assertEqual(created.status_code, 403)
                row = Scan.objects.get()
            else:
                self.assertEqual(created.status_code, 201)
                row = Scan.objects.get(pk=created.json()["id"])
                self.assertEqual(row.created_by, self.users[role].pk)
            detail = self.url + str(row.pk) + "/"
            self.assertEqual(self.client.get(detail).status_code, 200)
            status = 204 if role in {"OWNER", "ADMIN"} else 403
            self.assertEqual(self.client.delete(detail).status_code, status)

    def test_missing_project_and_nonmember_are_indistinguishable(self):
        row = self.stub()
        row.save()
        self.client.force_authenticate(self.users["OUTSIDER"])
        with patch("security_scanner.views.analyze") as worker:
            for url in (self.url, f"/api/projects/{uuid4()}/security-scans/"):
                detail = url + str(row.pk) + "/"
                for result in (self.client.get(url), self.client.get(detail), self.client.delete(detail),
                               self.client.generic("POST", url, b"bad", content_type="application/json")):
                    self.assertEqual(result.status_code, 404)
                    self.assertEqual(result.json(), {"detail": "Not found."})
            worker.assert_not_called()
        self.assertTrue(Scan.objects.exists())

    def test_unknown_role_is_denied(self):
        user = self.users["MEMBER"]
        WorkspaceMembership.objects.filter(user=user).update(role="UNKNOWN")
        self.client.force_authenticate(user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.post().status_code, 403)
        self.assertEqual(self.client.delete(self.url + str(uuid4()) + "/").status_code, 403)

    def test_revocation_during_analysis(self):
        user = self.users["MEMBER"]
        self.client.force_authenticate(user)

        def revoke(source):
            WorkspaceMembership.objects.filter(user=user).delete()
            return [], False

        with patch("security_scanner.views.analyze", side_effect=revoke):
            self.assertEqual(self.post().status_code, 404)
        self.assertFalse(Scan.objects.exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_cross_project_detail_delete_and_list(self):
        row = self.stub()
        row.save()
        detail = self.other_url + str(row.pk) + "/"
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.assertEqual(self.client.delete(detail).status_code, 404)
        self.assertEqual(self.client.get(self.other_url).json()["count"], 0)
        self.assertTrue(Scan.objects.exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_redaction_and_sanitized_audit_lifecycle(self):
        marker = "never_echo_this_marker"
        source = f'password = "{marker}"\neval({marker})  # <script>{marker}</script>'
        with CaptureQueriesContext(connection) as captured:
            created = self.upload(source.encode(), marker + ".py")
        self.assertEqual(created.status_code, 201)
        self.assertNotIn(marker, str(captured.captured_queries))
        row = Scan.objects.get()
        self.assertEqual(row.finding_count, 2)
        self.assertEqual(row.source_bytes, len(source))
        self.assertEqual(row.findings.count(), 2)
        detail = self.url + str(row.pk) + "/"
        self.assertEqual(self.client.get(detail).json(), created.json())
        self.assertIn("Potential issues", created.json()["assessment"])
        self.assertNotIn(marker, created.content.decode())
        self.assertNotIn("<script>", created.content.decode())
        self.assertNotIn(marker, str(list(Scan.objects.values())))
        self.assertNotIn(marker, str(list(Finding.objects.values())))
        self.assertNotIn(marker, self.client.get(self.url).content.decode())
        self.assertEqual(self.client.delete(detail).status_code, 204)
        self.assertFalse(Finding.objects.exists())
        self.assertFalse(Scan.objects.exists())
        events = AuditLog.objects.order_by("occurred_at")
        self.assertEqual([e.action for e in events], ["SECURITY_SCAN_CREATED", "SECURITY_SCAN_DELETED"])
        for event in events:
            self.assertEqual((event.object_id, event.object_type, event.actor_id, event.details),
                             (row.pk, "SCAN", self.owner.pk, {}))
            self.assertEqual((event.workspace_id, event.project_id), (self.workspace.pk, self.project.pk))
        self.assertNotIn(marker, str(list(events.values())))
        with self.assertRaises(ValueError):
            record_audit(actor=self.owner, object_id=row.pk, workspace_id=self.workspace.pk,
                         action="SECURITY_SCAN_CREATED", details={"code": marker})

    def test_audit_failure_rolls_back_create_and_delete(self):
        with patch("audit.services.AuditLog.objects.create", side_effect=IntegrityError("private")):
            result = self.post("eval(x)")
        self.assertEqual(result.status_code, 503)
        self.assertNotIn(b"private", result.content)
        self.assertFalse(Scan.objects.exists())
        self.assertFalse(Finding.objects.exists())
        row = self.stub()
        row.save()
        with patch("audit.services.AuditLog.objects.create", side_effect=IntegrityError("private")):
            result = self.client.delete(self.url + str(row.pk) + "/")
        self.assertEqual(result.status_code, 503)
        self.assertTrue(Scan.objects.filter(pk=row.pk).exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_invalid_and_unsupported_json(self):
        for raw in (b"null", b"[]", b'{"code":42}', b'{"code":"pass","code":"pass"}',
                    b'{"code":"pass","project_id":1}', b'{"code":"\\ud800"}',
                    b'{"code":""}', b"\xff", b"[" * 5000, b"bad"):
            cache.clear()
            response = self.client.generic("POST", self.url, raw, content_type="application/json")
            self.assertEqual(response.status_code, 400)
        response = self.client.post(self.url, {"language": "ruby", "code": "pass"}, format="json")
        self.assertEqual(response.status_code, 415)
        self.assertEqual(self.client.generic("POST", self.url, b"pass", content_type="text/plain").status_code, 415)
        self.assertFalse(Scan.objects.exists())

    def test_reject_binary_malformed_and_multiple_files(self):
        for data in (b"", b"#\xff", b"x = '\x00'", b"pass\n#\x01binary"):
            self.assertEqual(self.upload(data).status_code, 400)
        self.assertEqual(self.upload(b"pass", "test.py.exe").status_code, 415)
        file = SimpleUploadedFile("a.py", b"pass")
        another = SimpleUploadedFile("b.py", b"pass")
        self.assertEqual(self.client.post(self.url, {"file": [file, another]}).status_code, 400)
        self.assertEqual(self.client.post(self.url, {
            "code": "pass", "file": SimpleUploadedFile("a.py", b"pass")
        }).status_code, 400)
        result = self.client.generic("POST", self.url, b"invalid",
                                     content_type="multipart/form-data; boundary=x")
        self.assertEqual(result.status_code, 400)
        self.assertFalse(Scan.objects.exists())

    def test_malformed_source_does_not_leak_diagnostics(self):
        marker = "sensitive_syntax_marker"
        with self.assertLogs("django.request", "WARNING") as logs:
            response = self.post(f'password = "{marker}')
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(marker, response.content.decode())
        self.assertNotIn(marker, str(logs.output))
        self.assertFalse(Scan.objects.exists())

    def test_byte_and_envelope_limits(self):
        code = "pass\n#" + "x" * (MAX_BYTES - 6)
        self.assertEqual(self.post(code).status_code, 201)
        self.assertEqual(self.upload(code.encode()).status_code, 201)
        self.assertEqual(self.post(code[:-1] + "\u00e9").status_code, 413)
        self.assertEqual(self.upload(code.encode() + b"x").status_code, 413)
        self.assertEqual(self.client.generic("POST", self.url, b"x" * (MAX_BODY + 1),
                                             content_type="application/json").status_code, 413)
        self.assertEqual(Scan.objects.count(), 2)

    def test_worker_failure_is_generic_and_atomic(self):
        for exc, status in [(AnalysisLimit, 422), (AnalyzerUnavailable, 503)]:
            with patch("security_scanner.views.analyze", side_effect=exc("sensitive")):
                response = self.post()
            self.assertEqual(response.status_code, status)
            self.assertNotIn(b"sensitive", response.content)
        self.assertFalse(Scan.objects.exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_quota_rechecked_under_lock_and_reclaimed_by_delete(self):
        Scan.objects.bulk_create([self.stub() for _ in range(MAX_SCANS - 1)])
        with CaptureQueriesContext(connection) as captured:
            self.assertEqual(self.post().status_code, 201)
        sql = [q["sql"].upper() for q in captured.captured_queries]
        lock = next(i for i, q in enumerate(sql) if "FOR UPDATE" in q and "WORKSPACES_PROJECT" in q)
        self.assertTrue(any("COUNT(" in q and "SECURITY_SCANNER_SCAN" in q for q in sql[lock + 1:]))
        with patch("security_scanner.views.analyze") as worker:
            self.assertEqual(self.post().status_code, 409)
            worker.assert_not_called()
        self.assertEqual(self.client.delete(self.url + str(Scan.objects.first().pk) + "/").status_code, 204)
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(Scan.objects.count(), MAX_SCANS)

    def test_bounded_summary_pagination(self):
        Scan.objects.bulk_create([self.stub() for _ in range(55)])
        first = self.client.get(self.url + "?page_size=999").json()
        self.assertEqual(first["count"], 55)
        self.assertEqual(len(first["results"]), 50)
        self.assertNotIn("findings", first["results"][0])
        second = self.client.get(self.url + "?page=2&page_size=50").json()
        self.assertEqual(len(second["results"]), 5)
        self.assertEqual(len({s["id"] for s in first["results"] + second["results"]}), 55)
        for query in ("page=0", "page_size=-1", "page=2&page=1", "page_size=aaaa", "project=1"):
            self.assertEqual(self.client.get(self.url + "?" + query).status_code, 400)

    def test_write_throttle_shared_across_projects_and_delete(self):
        for _ in range(10):
            self.assertEqual(self.post("").status_code, 400)
        self.assertEqual(self.client.delete(self.other_url + str(uuid4()) + "/").status_code, 429)
        response = self.post()
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.client.force_authenticate(self.users["ADMIN"])
        self.assertEqual(self.post("").status_code, 400)
        self.assertFalse(Scan.objects.exists())

    def test_read_throttle(self):
        for _ in range(60):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        response = self.client.get(self.other_url)
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)
