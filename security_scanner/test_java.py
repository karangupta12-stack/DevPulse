from unittest.mock import patch

import httpx
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings

from llm import configuration
from . import analyzer
from .java_catalog import JAVA_RULES
from .limits import MAX_BYTES, MAX_FINDINGS
from .models import Scan
from .test_assistance import CONFIG, reply
from .test_reporting import Fixture


CASES = {
    "SQL": ('stmt.executeQuery("SELECT * FROM t WHERE id=" + id);',
            'conn.prepareStatement("SELECT * FROM t WHERE id=?");'),
    "AUTH": ("http.authorizeHttpRequests(a -> a.anyRequest().permitAll());",
             "http.authorizeHttpRequests(a -> a.anyRequest().authenticated());"),
    "SECRET": ('String apiKey = "PRIVATE_MARKER";', 'String apiKey = System.getenv("KEY");'),
    "HASH": ('MessageDigest.getInstance("MD5");', 'MessageDigest.getInstance("SHA-256");'),
    "CSRF": ("http.csrf(AbstractHttpConfigurer::disable);", "http.csrf(withDefaults());"),
    "JWT": ("JWT.decode(token);", "JWT.require(algorithm).build().verify(token);"),
    "CONFIG": ("conn.setHostnameVerifier((h,s) -> true);",
               "conn.setHostnameVerifier(HttpsURLConnection.getDefaultHostnameVerifier());"),
    "EXEC": ("engine.eval(script);", 'engine.eval("1 + 1");'),
    "CMD": ("Runtime.getRuntime().exec(cmd);", 'new ProcessBuilder("tool", arg).start();'),
    "DESERIALIZE": ("in.readObject();", "mapper.readValue(data, Item.class);"),
    "XSS": ("response.getWriter().print(input);", 'response.getWriter().print("ok");'),
    "SSRF": ("restTemplate.getForObject(url, String.class);",
             'restTemplate.getForObject("https://example.org", String.class);'),
    "PATH": ("new File(root, name);", 'new File("safe.txt");'),
}


def scan_body(body):
    return analyzer.analyze_tree(("class Sample {\nvoid f(){\n" + body + "\n}\n}").encode(), "java")


class JavaRuleTests(SimpleTestCase):
    def test_constant_rules_with_equivalent_literals(self):
        long_literal = '"""\n' + '\\\n' * 2200 + 'MD5"""'
        rows, _ = scan_body("MessageDigest.getInstance(" + long_literal + ");")
        self.assertEqual([r["rule_id"] for r in rows], ["JAVA-HASH"])
        unsupported = '"\\\\u004dD5"'
        rows, _ = scan_body("MessageDigest.getInstance(" + unsupported + ");")
        self.assertEqual([r["rule_id"] for r in rows], ["JAVA-HASH"])
        self.assertIn("could not be interpreted", rows[0]["explanation"])
        for value in ('"MD5"', '"M\\1045"', '"""\n    MD5"""',
                      '"""\r\n    M\\1045"""'):
            with self.subTest(rule="HASH", value=value):
                rows, _ = scan_body("MessageDigest.getInstance(" + value + ");")
                self.assertEqual([r["rule_id"] for r in rows], ["JAVA-HASH"])
        for value in ('"SHA-256"', '"""\nSHA-256"""'):
            self.assertEqual(scan_body("MessageDigest.getInstance(" + value + ");")[0], [])
        for value in ('"sh"', '"\\163h"', '"""\nsh"""'):
            self.assertEqual([r["rule_id"] for r in scan_body(
                'new ProcessBuilder(' + value + ', "-c", input);')[0]], ["JAVA-CMD"])
        for value in ('"tool"', '"""\ntool"""'):
            self.assertEqual(scan_body('new ProcessBuilder(' + value + ', input);')[0], [])

    def test_text_block_credential_values(self):
        cases = [
            ('""', False),
            ('"""\n"""', False),
            ('"""\r\n    """', False),
            ('"""\n\u2003"""', False),
            ('"""\n    \\\n    """', False),
            ('"""\n    \\\n"""', True),
            ('"""\n\u2003\\\n"""', True),
            ('"""\n    \n    """', True),
            ('"""\n    \\s"""', True),
            ('"""\n    \\t"""', True),
            ('"""\n    value"""', True),
            ('"""\r\n    value\r\n    next\r\n    """', True),
            ('"""\n    ' + 'é' * 2048 + '"""', True),
            ('"""\n    ' + 'x' * 120000 + '"""', True),
        ]
        for literal, expected in cases:
            with self.subTest(case=literal[:20], expected=expected):
                rows, _ = scan_body('String password = ' + literal + ';')
                self.assertEqual(bool(rows), expected)
                self.assertNotIn('value', str(rows))

    def test_all_rules_and_lines(self):
        rows, truncated = scan_body("\n".join(pair[0] for pair in CASES.values()))
        self.assertFalse(truncated)
        self.assertEqual([(r["rule_id"], r["line_number"]) for r in rows],
                         [("JAVA-" + key, n) for n, key in enumerate(CASES, 3)])
        self.assertEqual({r["rule_id"] for r in rows}, set(JAVA_RULES))
        for row in rows:
            for key in ("severity", "confidence", "cwe", "owasp", "snippet", "explanation", "fix"):
                self.assertTrue(row[key])
        self.assertNotIn("PRIVATE_MARKER", str(rows))

    def test_safe_counterparts(self):
        self.assertEqual(scan_body("\n".join(pair[1] for pair in CASES.values())), ([], False))

    def test_secondary_patterns(self):
        rows, _ = scan_body('''http.csrf().disable();
http.csrf(c -> c.disable());
jdbcTemplate.queryForList(String.format("SELECT %s", col));
new ProcessBuilder("/bin/sh", "-c", input);
new ObjectInputStream(stream);
Paths.get(root, name);
new URL(url);
Algorithm.none();
DriverManager.getConnection(url, user, "fixture");''')
        self.assertEqual([row["rule_id"] for row in rows], ["JAVA-" + suffix for suffix in
                         "CSRF CSRF SQL CMD DESERIALIZE PATH SSRF JWT SECRET".split()])

    def test_secret_spans_and_worker_output(self):
        values = ["x" * n for n in (1, 254, 255, 256, 257, 4096, 150000)] + ["é" * 512]
        body = 'String password = "";\n' + "\n".join('password="' + v + '";' for v in values)
        run_worker = analyzer._run_worker

        def check_output(*args, **kwargs):
            result = run_worker(*args, **kwargs)
            self.assertNotIn(b"xxxx", result.stdout)
            self.assertNotIn("é".encode(), result.stdout)
            return result

        with patch.object(analyzer, "_run_worker", side_effect=check_output) as run:
            rows, _ = scan_body(body)
            self.assertIn("-I", run.call_args.args[0])
            self.assertIn("-S", run.call_args.args[0])
        self.assertEqual([(r["rule_id"], r["line_number"]) for r in rows],
                         [("JAVA-SECRET", i + 4) for i in range(len(values))])
        self.assertNotIn("xxxx", str(rows))
        self.assertNotIn("é", str(rows))

    def test_input_and_tree_limits(self):
        for raw in (b"class {", b"// only a comment", b"\xff", b"x" * (MAX_BYTES + 1)):
            with self.assertRaises(analyzer.InvalidSource):
                analyzer.analyze_tree(raw, "java")
        for body in ("{" * 120 + "}" * 120, "a();" * 9000):
            with self.assertRaises(analyzer.AnalysisLimit):
                scan_body(body)
        rows, truncated = scan_body("engine.eval(input);\n" * (MAX_FINDINGS + 1))
        self.assertTrue(truncated)
        self.assertEqual(len(rows), MAX_FINDINGS)


class JavaWorkflowTests(Fixture, TestCase):
    source = 'class T { String password = "PRIVATE_MARKER_' + "Z" * 4096 + '"; }'

    def submit(self, url=None):
        response = self.client.post(url or self.url, {"language": "java", "code": self.source}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertNotIn(b"PRIVATE_MARKER", response.content)
        return response.json()

    def test_upload_scope_and_validation(self):
        def upload(**headers):
            return self.client.post(self.url, {"file": SimpleUploadedFile("T.java", self.source.encode())},
                                    **headers)
        self.assertEqual(upload(HTTP_X_SCAN_LANGUAGE="javascript").status_code, 415)
        bad = self.client.post(self.url, {"language": "java", "code": "class {"}, format="json")
        self.assertEqual(bad.status_code, 400)
        response = upload()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["language"], "java")
        foreign = self.url.replace(str(self.project.pk), str(self.other.pk)) + response.json()["id"] + "/"
        self.assertEqual(self.client.get(foreign).status_code, 404)
        self.assertEqual(self.client.get(foreign + "export/pdf/").status_code, 404)
        self.auth("VIEWER")
        self.assertEqual(upload().status_code, 403)
        self.auth("OUTSIDE")
        self.assertEqual(upload().status_code, 404)

    def test_reports_remediation_and_comparison(self):
        original = self.submit()
        item = self.url + original["id"] + "/"
        self.assertIn(original["id"].encode(), self.client.get(self.url).content)
        for kind in ("markdown", "pdf"):
            export = self.client.get(item + "export/" + kind + "/")
            self.assertEqual(export.status_code, 200)
            self.assertIn(b"Java", export.content)
            self.assertIn(b"JAVA-SECRET", export.content)
            self.assertNotIn(b"PRIVATE_MARKER", export.content)
        first = original["findings"][0]["id"]
        task = self.client.post(item + "findings/" + first + "/task/", {}, format="json")
        self.assertEqual(task.status_code, 201)
        newer = self.submit(item + "rescan/")
        current = newer["findings"][0]
        self.assertIsNone(current["task"])
        self.assertEqual(newer["comparison"]["candidates"], [{"previous": first, "current": current["id"]}])
        confirm = self.url + newer["id"] + "/findings/" + current["id"] + "/confirm/" + first + "/"
        self.assertEqual(self.client.post(confirm).json(), task.json())
        self.assertEqual(self.submit(self.item + "rescan/")["comparison"], {"status": "incompatible"})
        Scan.objects.filter(pk=original["id"], ruleset="java-v1").update(ruleset="old")
        self.assertEqual(self.submit(item + "rescan/")["comparison"], {"status": "incompatible"})

    @override_settings(**CONFIG)
    def test_java_consent_and_redaction(self):
        configuration.activate()
        scan = self.submit()
        path = self.url + scan["id"] + "/findings/" + scan["findings"][0]["id"] + "/ai/"
        context = {"framework": "spring-boot"}
        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", return_value=reply()) as transport:
            wrong = self.client.post(path + "preview/", {"context": {"framework": "react"}}, format="json")
            self.assertEqual(wrong.status_code, 400)
            preview = self.client.post(path + "preview/", {"context": context}, format="json")
            self.assertEqual(preview.status_code, 200)
            self.assertIn("Java", preview.json()["instructions"])
            self.assertNotIn(b"PRIVATE_MARKER", preview.content)
            body = dict(provider="groq", consent=False, context=context, preview_token=preview.json()["preview_token"])
            self.assertEqual(self.client.post(path, body, format="json").status_code, 400)
            transport.assert_not_called()
            body["consent"] = True
            self.assertEqual(self.client.post(path, body, format="json").status_code, 200)
            self.assertNotIn(b"PRIVATE_MARKER", transport.call_args.args[0].content)
            self.assertIn(b"JAVA-SECRET", transport.call_args.args[0].content)
            self.assertEqual(self.client.post(path, body, format="json").status_code, 429)
            transport.assert_called_once()

