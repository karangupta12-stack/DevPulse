"""Browser smoke test intended only for the guarded disposable launcher."""
import os
import subprocess
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.db import connection
from rest_framework_simplejwt.tokens import AccessToken

from users.models import User
from workspaces.models import Project, Workspace


ROOT = Path(__file__).resolve().parent.parent


@override_settings(CORS_ALLOWED_ORIGINS=["http://127.0.0.1:5175"], LLM_PROVIDER="none")
class SecurityBrowserSmoke(StaticLiveServerTestCase):
    def test_authenticated_security_workflow(self):
        if os.environ.get("DJANGO_SETTINGS_MODULE") != "test_infrastructure.settings":
            self.fail("This smoke test requires the isolated launcher.")
        backend = urlsplit(self.live_server_url)
        if backend.scheme != "http" or backend.hostname != "localhost" or backend.port in (None, 8000, 5432, 5173, 5175):
            self.fail("Unsafe browser backend origin.")
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user, (SELECT system_identifier::text FROM pg_control_system())")
            database, username, server_id = cursor.fetchone()
        if (database != os.environ.get("DP_DB_NAME") or username != os.environ.get("DP_DB_USER")
                or server_id != os.environ.get("DP_SERVER_ID")):
            self.fail("Disposable database identity mismatch.")
        user = User.objects.create_user(email="browser-smoke@example.test", name="Browser")
        workspace = Workspace.objects.create(name="Browser workspace", owner=user)
        Project.objects.create(name="Browser project", workspace=workspace)
        token = str(AccessToken.for_user(user))
        keys = ("SystemRoot", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP")
        env = {key: os.environ[key] for key in keys if key in os.environ}
        if os.name == "nt" and env.get("SystemRoot"):
            env["SystemDrive"] = os.path.splitdrive(env["SystemRoot"])[0]
        env["VITE_API_URL"] = self.live_server_url
        env["VITE_TEST_RUN_ID"] = os.environ["DP_RUN_ID"]
        env["ISOLATED_RUN_ID"] = os.environ["DP_RUN_ID"]
        env["ISOLATED_API_ORIGIN"] = self.live_server_url
        env["ISOLATED_FRONTEND_ORIGIN"] = "http://127.0.0.1:5175"
        frontend = ROOT / "frontend"
        vite = frontend / "node_modules" / "vite" / "bin" / "vite.js"
        process = subprocess.Popen(["node", str(vite), "--host", "127.0.0.1", "--port", "5175",
                                    "--strictPort", "--bypass-lock"], cwd=frontend, env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                if process.poll() is not None:
                    self.fail("Isolated browser Vite server stopped during startup.")
                try:
                    with urllib.request.urlopen("http://127.0.0.1:5175/src/api/axios.ts", timeout=1) as response:
                        source = response.read().decode("utf-8")
                        if env["VITE_TEST_RUN_ID"] in source and self.live_server_url in source:
                            break
                except OSError:
                    time.sleep(0.1)
            else:
                self.fail("Isolated browser Vite server did not start.")
            env["SMOKE_TOKEN"] = token
            result = subprocess.run(["node", "e2e/security-real-smoke.mjs"], cwd=frontend, env=env,
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            print(result.stdout.strip())
            cli = frontend / "node_modules" / "@playwright" / "test" / "cli.js"
            legacy = subprocess.run(["node", str(cli), "test", "e2e/smoke.spec.ts",
                                     "--output", "../.test-runs/legacy-playwright",
                                     "--workers", "1", "--reporter", "line"], cwd=frontend,
                                    env=env, capture_output=True, text=True, timeout=90)
            self.assertEqual(legacy.returncode, 0, legacy.stdout + legacy.stderr)
            print(legacy.stdout.strip())
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)

