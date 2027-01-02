import json
from unittest.mock import patch

import httpx
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from audit.models import AuditLog
from llm import configuration
from .test_assistance import CONFIG, reply
from .test_reporting import Fixture
from .models import Scan


SAMPLES = {
    "java": ("java", "class Sample { String apiKey = \"fixture\"; }", "JAVA-SECRET"),
    "python": ("py", "eval(user_input)", "PY-EXEC"),
    "javascript": ("js", "eval(user_input);", "JS-EXEC"),
    "jsx": ("jsx", "const x = <div dangerouslySetInnerHTML={{__html: user_input}}/>;", "JS-XSS"),
    "typescript": ("ts", "const x: string = user_input; eval(x);", "JS-EXEC"),
    "tsx": ("tsx", "const x: string = user_input; const v = <div dangerouslySetInnerHTML={{__html: x}}/>;", "JS-XSS"),
}


class LanguageWorkflowTests(Fixture, TestCase):
    @override_settings(**CONFIG)
    def test_long_secret_redacted_in_api_reports_and_ai_preview(self):
        configuration.activate()
        marker = 'PRIVATE_BOUNDARY_MARKER_' + 'Z' * 4096
        scan = self.create('typescript', 'const apiKey: string = `' + marker + '`;')
        self.assertEqual(scan['findings'][0]['rule_id'], 'JS-SECRET')
        self.assertNotIn(marker, json.dumps(scan))
        item = self.url + scan['id'] + '/'
        for suffix in ('', 'export/markdown/', 'export/pdf/'):
            response = self.client.get(item + suffix)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(marker.encode(), response.content)
            self.assertNotIn(b'PRIVATE_BOUNDARY_MARKER', response.content)
        path = item + 'findings/' + scan['findings'][0]['id'] + '/ai/preview/'
        with patch.object(httpx.AsyncHTTPTransport, 'handle_async_request') as transport:
            preview = self.client.post(path, {'context': {'framework': 'node'}}, format='json')
            self.assertEqual(preview.status_code, 200)
            self.assertEqual(preview.json()['data']['snippet'], '[credential] = [redacted]')
            self.assertNotIn(marker.encode(), preview.content)
            self.assertNotIn(b'PRIVATE_BOUNDARY_MARKER', preview.content)
            transport.assert_not_called()

    def create(self, language, code, url=None):
        response = self.client.post(url or self.url, {"code": code, "language": language}, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def test_pasted_languages_and_details(self):
        for language, (_, source, expected) in SAMPLES.items():
            with self.subTest(language=language):
                row = self.create(language, source)
                self.assertEqual(row["language"], language)
                self.assertEqual(row["findings"][0]["rule_id"], expected)
                self.assertTrue(row["findings"][0]["fingerprint"])
                detail = self.client.get(self.url + row["id"] + "/")
                self.assertEqual(detail.status_code, 200)
                self.assertEqual(detail.json()["language"], language)
                self.assertTrue(row["findings"][0]["cwe"].startswith("CWE-"))
                self.assertTrue(row["findings"][0]["owasp"])

    def test_upload_extensions_and_explicit_matching_language(self):
        for language, (extension, source, expected) in SAMPLES.items():
            with self.subTest(language=language):
                response = self.client.post(self.url, {"file": SimpleUploadedFile("sample." + extension, source.encode())},
                                            HTTP_X_SCAN_LANGUAGE=language)
                self.assertEqual(response.status_code, 201, response.content)
                self.assertEqual(response.json()["language"], language)
                self.assertEqual(response.json()["findings"][0]["rule_id"], expected)

    def test_language_validation_and_malformed_input(self):
        for data, expected in [({"code": "pass", "language": "ruby"}, 415),
                               ({"code": "pass", "language": None}, 415),
                               ({"code": "const = ;", "language": "javascript"}, 400),
                               ({"code": "const x: = ;", "language": "typescript"}, 400)]:
            self.assertEqual(self.client.post(self.url, data, format="json").status_code, expected)
        response = self.client.post(self.url, {"file": SimpleUploadedFile("a.ts", b"const x=1")},
                                    HTTP_X_SCAN_LANGUAGE="javascript")
        self.assertEqual(response.status_code, 415)
        self.assertEqual(self.client.post(self.url, {"file": SimpleUploadedFile("a.rb", b"x")}).status_code, 415)

    def test_js_exports_task_rescan_and_confirmation(self):
        original = self.create("javascript", 'const secret = "PRIVATE_SAMPLE"; eval(input);')
        item = self.url + original["id"] + "/"
        for kind in ("markdown", "pdf"):
            response = self.client.get(item + "export/" + kind + "/")
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"JavaScript", response.content)
            self.assertIn(b"JS-SECRET", response.content)
            self.assertNotIn(b"PRIVATE_SAMPLE", response.content)
        first = original["findings"][0]
        task_response = self.client.post(item + "findings/" + first["id"] + "/task/", {}, format="json")
        self.assertEqual(task_response.status_code, 201)
        task = task_response.json()
        newer = self.create("javascript", 'const secret = "DIFFERENT_SECRET"; eval(input);', item + "rescan/")
        current = newer["findings"][0]
        self.assertIsNone(current["task"])
        self.assertEqual(newer["comparison"]["candidates"][0], {"previous": first["id"], "current": current["id"]})
        confirm = self.url + newer["id"] + "/findings/" + current["id"] + "/confirm/" + first["id"] + "/"
        self.assertEqual(self.client.post(confirm).json(), task)
        self.assertEqual(self.client.post(confirm).json(), task)
        self.assertTrue(AuditLog.objects.filter(action="SECURITY_LINK_CONFIRMED").exists())

    def test_cross_language_comparison_incompatible(self):
        original = self.create("javascript", "eval(input);")
        item = self.url + original["id"] + "/"
        result = self.create("typescript", "eval(input);", item + "rescan/")
        self.assertEqual(result["comparison"], {"status": "incompatible"})
        self.assertIsNone(result["findings"][0]["task"])
        confirm = self.url + result["id"] + "/findings/" + result["findings"][0]["id"] + "/confirm/" + original["findings"][0]["id"] + "/"
        self.assertEqual(self.client.post(confirm).status_code, 409)
        Scan.objects.filter(pk=original["id"]).update(ruleset="old")
        result = self.create("javascript", "eval(input);", item + "rescan/")
        self.assertEqual(result["comparison"], {"status": "incompatible"})

    def test_role_isolation_and_admission(self):
        scan = self.create("javascript", "eval(input);")
        foreign = self.url.replace(str(self.project.pk), str(self.other.pk)) + scan["id"] + "/"
        self.assertEqual(self.client.get(foreign).status_code, 404)
        self.assertEqual(self.client.get(foreign + "export/markdown/").status_code, 404)
        self.assertEqual(self.client.post(foreign + "rescan/", {"code": "eval(x)", "language": "javascript"}, format="json").status_code, 404)
        self.auth("VIEWER")
        self.assertEqual(self.client.post(self.url, {"code": "eval(x)", "language": "javascript"}, format="json").status_code, 403)
        self.auth("OUTSIDE")
        self.assertEqual(self.client.post(self.url, {"code": "eval(x)", "language": "javascript"}, format="json").status_code, 404)
        self.auth("MEMBER")
        from .models import ScanPermit
        ScanPermit.objects.create(user_id=self.users["MEMBER"].pk)
        self.assertEqual(self.client.post(self.url, {"code": "eval(x)", "language": "javascript"}, format="json").status_code, 429)

    @override_settings(**CONFIG)
    def test_ai_preview_consent_and_disabled(self):
        configuration.activate()
        scan = self.create("tsx", 'const x: string = user; eval(x);')
        path = self.url + scan["id"] + "/findings/" + scan["findings"][0]["id"] + "/ai/"
        context = {"framework": "react"}
        preview = self.client.post(path + "preview/", {"context": context}, format="json")
        self.assertEqual(preview.status_code, 200, preview.content)
        info = preview.json()
        self.assertIn("TSX", info["instructions"])
        self.assertEqual(info["data"]["rule"], "JS-EXEC")
        self.assertNotIn("user", json.dumps(info["data"]))
        body = {"provider": "groq", "consent": True, "preview_token": info["preview_token"], "context": context}
        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", return_value=reply()) as transport:
            self.assertEqual(self.client.post(path, body, format="json").status_code, 200)
            self.assertEqual(transport.call_count, 1)
            self.assertEqual(self.client.post(path, body, format="json").status_code, 429)
        self.assertEqual(self.client.post(path + "preview/", {"context": {"framework": "django"}}, format="json").status_code, 400)
        with self.settings(LLM_PROVIDER="none"):
            self.assertEqual(self.client.post(path + "preview/", {}, format="json").status_code, 503)
