from unittest.mock import patch
from django.test import SimpleTestCase
from .analyzer import analyze_javascript, AnalysisLimit, AnalyzerUnavailable, InvalidSource
from .javascript_catalog import JS_RULES
from .limits import MAX_FINDINGS


FIXTURES = {
    "JS-SQL": ('db.query(`SELECT * FROM users WHERE id=${user}`)', 'db.query("SELECT * FROM users WHERE id=?", [user])'),
    "JS-AUTH": ('const authRequired = false', 'const authRequired = true'),
    "JS-SECRET": ('const apiKey = "PRIVATE_TEST_MARKER"', 'const apiKey = process.env.API_KEY'),
    "JS-HASH": ('crypto.createHash("md5")', 'crypto.createHash("sha256")'),
    "JS-CSRF": ('const csrfProtection = false', 'const csrfProtection = true'),
    "JS-JWT": ('jwt.decode(token)', 'jwt.verify(token, key, {algorithms:["RS256"]})'),
    "JS-CONFIG": ('const opts = {rejectUnauthorized: false}', 'const opts = {rejectUnauthorized: true}'),
    "JS-EXEC": ('eval(user)', 'JSON.parse(user)'),
    "JS-CMD": ('child_process.exec(command)', 'execFile("ls", ["-l"])'),
    "JS-DESERIALIZE": ('serialize.unserialize(input)', 'JSON.parse(input)'),
    "JS-XSS": ('element.innerHTML = content', 'element.textContent = content'),
    "JS-SSRF": ('fetch(destination)', 'fetch("https://example.test/")'),
    "JS-PATH": ('fs.readFile(path)', 'fs.readFile("/tmp/fixed")'),
}


class JavaScriptDetectionTests(SimpleTestCase):
    def test_credential_lengths_quotes_and_all_languages(self):
        lengths = (200, 254, 255, 256, 257, 512, 1024, 4096)
        for language in ('javascript', 'jsx', 'typescript', 'tsx'):
            lines = []
            for quote in ('"', "'", '`'):
                for length in lengths:
                    lines.append(f'const id{len(lines)}_apiKey = {quote}{"Z" * length}{quote};')
                lines.append(f'const id{len(lines)}_apiKey = {quote}{quote};')
            lines += ['const wide_secret = "é" .repeat(2);',
                      'const dynamic_secret = `${process.env.KEY}`;',
                      'const unicode_secret = "' + '🔒' * 150 + '";',
                      'const ' + 'a' * 300 + '_apiKey = "hidden";',
                      'const config = {"' + 'a' * 300 + '_secret": "hidden"};']
            rows, truncated = analyze_javascript('\n'.join(lines).encode(), language)
            expected = [i for i in range(1, 28) if i % 9 != 0] + [30, 31, 32]
            with self.subTest(language=language):
                self.assertFalse(truncated)
                self.assertEqual([r['line_number'] for r in rows if r['rule_id'] == 'JS-SECRET'], expected)
                self.assertNotIn('ZZZZZZ', str(rows))
                self.assertNotIn('🔒', str(rows))

    def test_long_credential_not_copied_to_worker_output(self):
        import os
        import subprocess
        import sys
        import sysconfig
        from pathlib import Path
        marker = b'UNIQUE_PRIVATE_' + b'Z' * 4096
        worker = Path(__file__).with_name('worker.py').resolve()
        executable = sys._base_executable if os.name == 'nt' else sys.executable
        from .analyzer import _run_worker
        response = _run_worker([executable, '-I', '-S', '-B', '-W', 'ignore', str(worker),
                                'javascript', str(Path(sysconfig.get_path('purelib')).resolve()), 'detect'],
                               source=b'const apiKey = "' + marker + b'";', timeout=4,
                               cwd=worker.parent,
                               env={k: os.environ[k] for k in ('SystemRoot', 'WINDIR') if k in os.environ})
        self.assertEqual(response.returncode, 0)
        self.assertIn(b'JS-SECRET', response.stdout)
        self.assertNotIn(marker, response.stdout)

    def test_positive_negative_and_catalog_mappings(self):
        self.assertEqual(set(FIXTURES), set(JS_RULES))
        source = '\n'.join(value[0] for value in FIXTURES.values()).encode()
        rows, truncated = analyze_javascript(source, 'javascript')
        self.assertFalse(truncated)
        self.assertEqual([(r['rule_id'], r['line_number']) for r in rows],
                         [(rule, i) for i, rule in enumerate(FIXTURES, 1)])
        self.assertNotIn('PRIVATE_TEST_MARKER', str(rows))
        for row in rows:
            self.assertRegex(row['cwe'], r'^CWE-\d+$')
            self.assertRegex(row['owasp'], r'^A\d\d:2021$')
            for key in ('snippet', 'explanation', 'fix', 'severity', 'confidence'):
                self.assertTrue(row[key])
        safe = '\n'.join(value[1] for value in FIXTURES.values()).encode()
        self.assertEqual(analyze_javascript(safe, 'javascript'), ([], False))

    def test_all_four_modes(self):
        cases = [('javascript', 'eval(x);'), ('jsx', 'const x = <div dangerouslySetInnerHTML={{__html: html}}/>;'),
                 ('typescript', 'const x: string = "x"; eval(x);'),
                 ('tsx', 'const x: string = "x"; const y = <div dangerouslySetInnerHTML={{__html: x}}/>;')]
        for language, source in cases:
            with self.subTest(language=language):
                rows, _ = analyze_javascript(source.encode(), language)
                self.assertIn('JS-XSS' if language in ('jsx', 'tsx') else 'JS-EXEC',
                              [row['rule_id'] for row in rows])

    def test_line_deduplication_truncation_and_redaction(self):
        rows, truncated = analyze_javascript(b'eval(x); eval(y);\n' * (MAX_FINDINGS + 2), 'javascript')
        self.assertTrue(truncated)
        self.assertEqual(len(rows), MAX_FINDINGS)
        self.assertTrue(all(row['ambiguous'] for row in rows))
        self.assertEqual([r['line_number'] for r in rows], list(range(1, MAX_FINDINGS + 1)))

    def test_invalid_source_and_limits(self):
        for source in (b'const = ;', b'\xff', b''):
            with self.subTest(source=source), self.assertRaises(InvalidSource):
                analyze_javascript(source, 'javascript')
        with self.assertRaises(AnalysisLimit):
            analyze_javascript(b'const x=1;\n' * 10000, 'typescript')
        with patch('security_scanner.analyzer.WALL_SECONDS', 0.0001):
            with self.assertRaises(AnalysisLimit):
                analyze_javascript(b'eval(x)', 'javascript')

    def test_worker_response_fails_closed(self):
        import subprocess
        for raw in (b'bad', b'[[1,"JS-SECRET",1,false]]', b'[[1,"PY-EXEC",0,false]]',
                    b'[[99,"JS-EXEC",0,false]]', b'[[1,"JS-EXEC",0,false],[1,"JS-EXEC",0,false]]'):
            with patch('security_scanner.analyzer._run_worker', return_value=subprocess.CompletedProcess([], 0, raw)):
                with self.assertRaises(AnalyzerUnavailable):
                    analyze_javascript(b'eval(x)', 'javascript')
