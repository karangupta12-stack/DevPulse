import subprocess
import tempfile
import os
import sys
import time
import threading
from pathlib import Path
from unittest.mock import AsyncMock, patch

from django.test import SimpleTestCase

from .analyzer import AnalysisLimit, AnalyzerUnavailable, InvalidSource, analyze, parse_syntax, _run_worker
from .asgi import limit_scan_body
from .catalog import RULES
from .limits import MAX_BODY, MAX_FINDINGS, MAX_NODES
from .inputs import uploaded_source


CASES = {
    "PY-SQL": 'cursor.execute(f"SELECT * FROM t WHERE id={user_id}")',
    "PY-AUTH": "permission_classes = [AllowAny]",
    "PY-PASSWORD": "user.password == supplied",
    "PY-SECRET": 'API_KEY = "private_test_marker"',
    "PY-HASH": "hashlib.md5(payload)",
    "PY-CSRF": "@csrf_exempt\ndef example(request): pass",
    "PY-JWT": 'jwt.decode(token, options={"verify_signature": False})',
    "PY-CONFIG": "DEBUG = True",
    "PY-EXEC": "eval(request.body)",
    "PY-CMD": "subprocess.run(command, shell=True)",
    "PY-DESERIALIZE": "pickle.loads(blob)",
    "PY-XSS": "mark_safe(request.GET['html'])",
    "PY-SSRF": "requests.get(request.GET['url'])",
    "PY-PATH": "open(os.path.join(ROOT, request.GET['path']))",
}


class AnalyzerTests(SimpleTestCase):
    def test_tree_sitter_languages_parse_in_real_worker(self):
        for language, code in [('javascript', b'const x = 42;'),
                               ('jsx', b'const x = <div>hello</div>;'),
                               ('typescript', b'const x: number = 42;'),
                               ('tsx', b'const x: number = 42; const y = <div>{x}</div>;')]:
            with self.subTest(language=language):
                self.assertIsNone(parse_syntax(code, language))

    def test_tree_sitter_rejects_invalid_and_wrong_languages(self):
        for code, language in [(b'const = ;', 'javascript'), (b'const x: = 2;', 'typescript'),
                               (b'// only a comment', 'jsx'), (b'\xff', 'tsx'),
                               (b'const x = 1;', 'python')]:
            with self.subTest(language=language), self.assertRaises(InvalidSource):
                parse_syntax(code, language)

    def test_tree_sitter_does_not_execute_or_import_source(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / 'unexpected'
            code = (f'import "nonexistent_module"; require("fs").writeFileSync({str(marker)!r}, "x");'
                    'while(true) {}')
            parse_syntax(code.encode(), 'javascript')
            self.assertFalse(marker.exists())

    def test_tree_sitter_resource_and_timeout_limits(self):
        with self.assertRaises(AnalysisLimit):
            parse_syntax(b'const x=1;\n' * 10000, 'javascript')
        with self.assertRaises(AnalysisLimit):
            parse_syntax(b'const x=' + b'a.' * 150 + b'z;', 'javascript')
        with patch('security_scanner.analyzer.WALL_SECONDS', 0.0001):
            with self.assertRaises(AnalysisLimit):
                parse_syntax(b'const x = 1;', 'javascript')

    def test_tree_sitter_missing_packages_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / 'executed'
            (Path(folder) / 'custom.pth').write_text(
                f'import pathlib; pathlib.Path({str(marker)!r}).touch()\n')
            with patch('security_scanner.analyzer.sysconfig.get_path', return_value=folder):
                with self.assertRaises(AnalyzerUnavailable):
                    parse_syntax(b'const x = 1;', 'javascript')
            self.assertFalse(marker.exists())

    def test_multipart_boundary_inside_source_is_accepted(self):
        body = (b'--BOUNDARY\r\nContent-Disposition: form-data; name="file"; '
                b'filename="a.py"\r\nContent-Type: text/x-python\r\n\r\n'
                b'x = "--BOUNDARY"\r\n# --BOUNDARY-extra\r\n'
                b'--BOUNDARY--\r\n')
        self.assertEqual(uploaded_source('multipart/form-data; boundary=BOUNDARY', body),
                         b'x = "--BOUNDARY"\r\n# --BOUNDARY-extra')

    def test_multipart_rejects_ambiguous_or_transformed_parts(self):
        prefix = b'--B\r\nContent-Disposition: form-data; name="file"; filename="x.py"\r\n'
        for extra in (b'Content-Transfer-Encoding: base64\r\n',
                      b'Content-Disposition: form-data; name="file"; filename="y.py"\r\n',
                      b'Invalid header\r\n'):
            with self.subTest(extra=extra), self.assertRaises(InvalidSource):
                uploaded_source('multipart/form-data; boundary=B',
                                prefix + extra + b'\r\npass\r\n--B--\r\n')

    async def test_asgi_collection_route_variants_are_bounded(self):
        for path in ('/api/projects/id/security-scans',
                     '/prefix/api/projects/id/security-scans/'):
            async def app(scope, receive, send):
                message = await receive()
                self.assertEqual(len(message['body']), MAX_BODY + 1)
                self.assertFalse(message['more_body'])
            receive = AsyncMock(return_value={'type': 'http.request',
                                              'body': b'x' * (MAX_BODY + 2),
                                              'more_body': False})
            await limit_scan_body(app)({'path': path}, receive, None)

    def test_all_categories_mappings_and_lines(self):
        lines = []
        expected = []
        for rule, example in CASES.items():
            expected.append((rule, len(lines) + 1))
            lines.extend(example.splitlines())
        rows, truncated = analyze("\n".join(lines).encode())
        self.assertFalse(truncated)
        self.assertEqual(len({row["category"] for row in rows}), 13)
        self.assertEqual(set(CASES), set(RULES))
        self.assertEqual([(row["rule_id"], row["line_number"]) for row in rows], expected)
        self.assertNotIn("private_test_marker", str(rows))
        snippets = {row["rule_id"]: row["snippet"] for row in rows}
        self.assertEqual(snippets["PY-EXEC"], "eval([redacted])")
        self.assertEqual(snippets["PY-CMD"], "run([redacted], shell=True)")
        for row in rows:
            self.assertRegex(row["cwe"], r"^CWE-\d+$")
            self.assertRegex(row["owasp"], r"^A\d\d:2021$")
            for field in ("severity", "confidence", "snippet", "explanation", "fix"):
                self.assertTrue(row[field])

    def test_safe_examples_and_comments(self):
        code = b"""
# eval(request.body)
message = "DEBUG = True"
cursor.execute("SELECT * FROM t WHERE id=%s", [user_id])
permission_classes = [IsAuthenticated]
SECRET_KEY = os.environ["SECRET_KEY"]
hashlib.sha256(payload)
hashlib.md5(data, usedforsecurity=False)
@csrf_protect
def handler(request): pass
jwt.decode(token, key, algorithms=["RS256"])
DEBUG = False
json.loads(payload)
subprocess.run(["echo", text], shell=False)
yaml.load(payload, Loader=yaml.SafeLoader)
HttpResponse(escape(text))
HttpResponse(text, content_type="text/plain")
requests.get(f"https://example.test/{page}")
user.check_password(password)
mark_safe("fixed")
url = "https://example.test"
requests.get(url, params={"page": page})
open("fixed.txt")
"""
        self.assertEqual(analyze(code), ([], False))

    def test_aliases_and_simple_local_assignments(self):
        rows, _ = analyze(b"""
from hashlib import sha1 as digest
import requests as client
from pickle import loads as load_data
digest(data)
client.post(url)
load_data(data)
q = "select * from t where x = %s" % x
cursor.execute(q)
""")
        self.assertEqual([row["rule_id"] for row in rows],
                         ["PY-HASH", "PY-SSRF", "PY-DESERIALIZE", "PY-SQL"])

    def test_no_execution_import_or_evaluation(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "unexpected"
            code = (f"open({str(marker)!r}, 'w').close()\n"
                    "import module_that_does_not_exist\nraise SystemExit(1)\nwhile True: pass")
            self.assertEqual(analyze(code.encode()), ([], False))
            self.assertFalse(marker.exists())

    def test_invalid_syntax_and_empty_module(self):
        for code in (b"# just a comment", b"if : broken", b"\xff"):
            with self.subTest(code=code), self.assertRaises(InvalidSource):
                analyze(code)

    def test_tree_depth_and_node_limits(self):
        for code in (b"a." * 150 + b"b", b"pass\n" * MAX_NODES):
            with self.subTest(size=len(code)), self.assertRaises(AnalysisLimit):
                analyze(code)

    def test_real_wall_deadline(self):
        with patch("security_scanner.analyzer.WALL_SECONDS", 0.0001):
            with self.assertRaises(AnalysisLimit):
                analyze(b"x = 1")

    def test_worker_protocol_fails_closed(self):
        for status, output in [(4, b""), (0, b"oops"), (0, b'[[1,"unknown",0]]'),
                               (0, b'[[0,"PY-SQL",1]]'), (0, b'[[1,"PY-SQL","payload"]]'),
                               (0, b'[[1,"unknown",0,false]]'), (0, b'[[0,"PY-SQL",1,false]]'),
                               (0, b'[[1,"PY-SQL","payload",false]]'), (0, b'[[1,"PY-SQL",1,1]]')]:
            with patch("security_scanner.analyzer._run_worker",
                       return_value=subprocess.CompletedProcess([], status, output)) as run:
                with self.assertRaises(AnalyzerUnavailable):
                    analyze(b"hidden_content")
                args, kwargs = run.call_args
                self.assertNotIn("hidden_content", str(args))
                self.assertNotIn("SECRET_KEY", kwargs["env"])
                self.assertEqual(kwargs["source"], b"hidden_content")

    def run_controlled_worker(self, program, source=b"pass", timeout=1.5):
        executable = sys._base_executable if os.name == "nt" else sys.executable
        return _run_worker([executable, "-I", "-S", "-c", program], source=source,
                           cwd=None, env={k: os.environ[k] for k in ("SystemRoot", "WINDIR")
                                          if k in os.environ}, timeout=timeout)

    def test_worker_output_overflow_terminates_and_reaps(self):
        created = []
        original = subprocess.Popen
        def capture(*args, **kwargs):
            process = original(*args, **kwargs)
            created.append(process)
            return process
        with patch("security_scanner.analyzer.subprocess.Popen", side_effect=capture):
            with self.assertRaises(AnalyzerUnavailable):
                self.run_controlled_worker("import sys,time; sys.stdout.buffer.write(b'x'*20000); sys.stdout.flush(); time.sleep(30)")
        self.assertEqual(len(created), 1)
        self.assertIsNotNone(created[0].wait(timeout=3))

    def test_stalled_reader_times_out_and_is_reaped(self):
        created = []
        original = subprocess.Popen
        def capture(*args, **kwargs):
            process = original(*args, **kwargs)
            created.append(process)
            return process
        start = time.monotonic()
        with patch("security_scanner.analyzer.subprocess.Popen", side_effect=capture):
            with self.assertRaises(AnalysisLimit):
                self.run_controlled_worker("import time; time.sleep(30)", b'x' * MAX_NODES * 5)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(len(created), 1)
        self.assertIsNotNone(created[0].wait(timeout=3))

    def test_worker_closes_stdout_then_hangs_is_reaped(self):
        with self.assertRaises(AnalysisLimit):
            self.run_controlled_worker("import os,time; os.close(1); time.sleep(30)")

    def test_late_startup_is_terminated_and_reaped(self):
        created = []
        launched = threading.Event()
        original = subprocess.Popen
        def delayed(*args, **kwargs):
            time.sleep(0.3)
            process = original(*args, **kwargs)
            created.append(process)
            launched.set()
            return process
        with patch("security_scanner.analyzer.subprocess.Popen", side_effect=delayed):
            with self.assertRaises(AnalysisLimit):
                self.run_controlled_worker("import time; time.sleep(30)", timeout=0.1)
            self.assertTrue(launched.wait(3))
            self.assertIsNotNone(created[0].wait(timeout=3))

    def test_worker_is_reaped_after_unexpected_wait_exception(self):
        original = subprocess.Popen
        created = []

        def launch(*args, **kwargs):
            process = original(*args, **kwargs)
            created.append(process)
            real_wait = process.wait
            calls = 0

            def fail_once(*wait_args, **wait_kwargs):
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise RuntimeError("controlled failure")
                return real_wait(*wait_args, **wait_kwargs)

            process.wait = fail_once
            return process

        with patch("security_scanner.analyzer.subprocess.Popen", side_effect=launch):
            with self.assertRaisesRegex(RuntimeError, "controlled failure"):
                self.run_controlled_worker("import os,time; os.close(1); time.sleep(30)")
        self.assertIsNotNone(created[0].wait(timeout=3))

    def test_deterministic_truncation_and_deduplication(self):
        source = b"eval(x); eval(y)\n" * (MAX_FINDINGS + 2)
        rows, truncated = analyze(source)
        self.assertTrue(truncated)
        self.assertEqual([r["line_number"] for r in rows], list(range(1, MAX_FINDINGS + 1)))
        self.assertEqual(analyze(source), (rows, True))

    async def test_asgi_body_cap_before_spooling(self):
        async def app(scope, receive, send):
            first, last = await receive(), await receive()
            self.assertEqual(len(first["body"] + last["body"]), MAX_BODY + 1)
            self.assertFalse(last["more_body"])
            self.assertEqual((await receive())["type"], "http.disconnect")

        receive = AsyncMock(side_effect=[
            {"type": "http.request", "body": b"x" * MAX_BODY, "more_body": True},
            {"type": "http.request", "body": b"yz", "more_body": True},
            {"type": "http.request", "body": b"more"},
            {"type": "http.disconnect"},
        ])
        await limit_scan_body(app)({"path": "/api/projects/id/security-scans/"}, receive, None)
        passthrough = AsyncMock()
        other = {"path": "/api/files/upload/"}
        await limit_scan_body(passthrough)(other, receive, None)
        passthrough.assert_awaited_once_with(other, receive, None)
