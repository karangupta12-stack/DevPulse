"""No network, Docker or database calls occur in these tests."""
import unittest
from unittest.mock import MagicMock, patch
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from pathlib import Path
import subprocess
import os
import sys

from .guard import (IsolationError, container_matches, identity, port_binding, verify_query,
                    verified_backup, verify_server_identifier)
from .run import cleanup, main
from . import execute


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.run = "a" * 32
        self.name = "devpulse-pg-test-" + self.run
        self.db = "dp_test_" + self.run
        self.user = "dp_user_" + self.run
        self.password = "b" * 64
        self.cid = "c" * 64
        self.data = {
            "Id": self.cid, "Name": "/" + self.name, "Mounts": [],
            "Config": {"Image": "postgres:16", "Labels": {
                "devpulse.test.run": self.run, "devpulse.test.purpose": "isolated-backend"}},
            "HostConfig": {"NetworkMode": "bridge", "Tmpfs": {"/var/lib/postgresql/data": "rw"}}, "State": {"Running": True},
            "NetworkSettings": {"Ports": {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "55432"}]}},
        }

    def validate(self):
        container_matches(self.data, run_id=self.run, name=self.name,
                          container_id=self.cid, image="postgres:16")

    def test_expected_values(self):
        identity(self.run, self.name, self.db, self.user, self.password)
        self.validate()
        self.assertEqual(port_binding(self.data, "5432/tcp"), 55432)
        verify_query((self.db, self.user, self.run), self.db, self.user, self.run)

    def test_reject_development_and_missing_credentials(self):
        for database, password in (("projectos_db", self.password), (self.db, "")):
            with self.subTest(database=database), self.assertRaises(IsolationError):
                identity(self.run, self.name, database, self.user, password)

    def test_container_ownership_and_mounts(self):
        for field, value in (("Id", "d" * 64), ("Name", "/other"), ("Mounts", [{"Source": "x"}])):
            with self.subTest(field=field):
                original = self.data[field]
                self.data[field] = value
                with self.assertRaises(IsolationError):
                    self.validate()
                self.data[field] = original
        self.data["Config"]["Labels"]["devpulse.test.run"] = "wrong"
        with self.assertRaises(IsolationError):
            self.validate()

    def test_missing_tmpfs_fails_closed(self):
        self.data["HostConfig"]["Tmpfs"] = {}
        with self.assertRaises(IsolationError):
            self.validate()

    def test_refuse_non_loopback_and_default_port(self):
        item = self.data["NetworkSettings"]["Ports"]["5432/tcp"][0]
        for host, port in (("0.0.0.0", "55432"), ("127.0.0.1", "5432"), ("127.0.0.1", "bad")):
            item.update(HostIp=host, HostPort=port)
            with self.subTest(host=host, port=port), self.assertRaises(IsolationError):
                port_binding(self.data, "5432/tcp")

    def test_reject_unexpected_published_ports(self):
        self.data["NetworkSettings"]["Ports"]["8080/tcp"] = [
            {"HostIp": "0.0.0.0", "HostPort": "18080"}
        ]
        with self.assertRaises(IsolationError):
            port_binding(self.data, "5432/tcp")

    def test_query_mismatch(self):
        for row in (("projectos_db", self.user, self.run), (self.db, "postgres", self.run),
                    (self.db, self.user, "other"), None):
            with self.assertRaises(IsolationError):
                verify_query(row, self.db, self.user, self.run)

    def test_server_identifier_must_match_container(self):
        verify_server_identifier("123456789", "123456789")
        for actual in ("0", "not-a-number", None):
            with self.assertRaises(IsolationError):
                verify_server_identifier(actual, "123456789")

    def test_backup_gate_uses_only_mocked_pg_restore(self):
        with TemporaryDirectory() as folder:
            archive = Path(folder) / "backup.dump"
            archive.write_bytes(b"x" * 100)
            cases = [
                (0, b";     dbname: projectos_db\nTABLE DATA\n", True),
                (0, b";     dbname: unrelated\nTABLE DATA\n", False),
                (0, b";     dbname: projectos_db_extra\nTABLE DATA\n", False),
                (1, b";     dbname: projectos_db\nTABLE DATA\n", False),
                (0, b";     dbname: projectos_db\n", False),
            ]
            for status, listing, accepted in cases:
                with self.subTest(status=status, accepted=accepted), patch(
                    "test_infrastructure.guard.subprocess.run",
                    return_value=subprocess.CompletedProcess([], status, listing),
                ) as runner:
                    if accepted:
                        self.assertEqual(verified_backup(archive), archive.resolve())
                    else:
                        with self.assertRaises(IsolationError):
                            verified_backup(archive)
                    self.assertEqual(runner.call_args_list[0].args[0][1], "--list")
                    if accepted:
                        self.assertEqual(runner.call_args_list[1].args[0][1], "--file")

    def test_docker_backup_verifier_has_no_network_or_persistent_storage(self):
        with TemporaryDirectory() as folder:
            archive = Path(folder) / "backup.dump"
            archive.write_bytes(b"x" * 100)
            result = subprocess.CompletedProcess([], 0, b";     dbname: projectos_db\nTABLE DATA\n")
            with patch("test_infrastructure.guard.subprocess.run", return_value=result) as runner:
                self.assertEqual(verified_backup(archive, "docker"), archive.resolve())
            self.assertEqual(runner.call_count, 2)
            for call in runner.call_args_list:
                command = call.args[0]
                self.assertEqual(command[:5], ["docker", "run", "--rm", "--interactive", "--network"])
                self.assertEqual(command[5], "none")
                self.assertIn("--read-only", command)
                self.assertIn("--tmpfs", command)
                self.assertNotIn(str(archive), command)

    def test_cleanup_targets_only_inspected_recorded_container(self):
        record = {"name": self.name, "id": self.cid, "image": "postgres:16", "database": self.db}
        with patch("test_infrastructure.run.inspect_container", return_value=self.data), patch(
            "test_infrastructure.run.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, (self.cid + "\n").encode()),
        ) as docker:
            cleanup(record, self.run)
            self.assertEqual(docker.call_args.args[0], ["docker", "rm", "--force", self.cid])
        record["database"] = "projectos_db"
        with patch("test_infrastructure.run.inspect_container") as inspect, patch(
            "test_infrastructure.run.subprocess.run"
        ) as docker:
            with self.assertRaises(IsolationError):
                cleanup(record, self.run)
            inspect.assert_not_called()
            docker.assert_not_called()

    def test_cleanup_does_nothing_on_container_mismatch(self):
        record = {"name": self.name, "id": self.cid, "image": "postgres:16", "database": self.db}
        self.data["Id"] = "d" * 64
        with patch("test_infrastructure.run.inspect_container", return_value=self.data), patch(
            "test_infrastructure.run.subprocess.run"
        ) as docker:
            with self.assertRaises(IsolationError):
                cleanup(record, self.run)
            docker.assert_not_called()

    def test_backup_failure_prevents_service_start(self):
        with patch("test_infrastructure.run.verified_backup", side_effect=IsolationError("missing")), \
             patch("test_infrastructure.run.launch") as launch, \
             patch("test_infrastructure.run.cleanup") as remove:
            with self.assertRaises(IsolationError):
                main(["--backup", "missing.dump"])
            launch.assert_not_called()
            remove.assert_not_called()

    def test_unsupported_flags_cannot_override_isolated_settings(self):
        with patch("test_infrastructure.run.verified_backup") as backup, \
             patch("test_infrastructure.run.launch") as launch:
            for flag in ("--settings=projectos.settings", "--testrunner=other"):
                with self.subTest(flag=flag), self.assertRaises(IsolationError):
                    main(["--backup", "fake.dump", "--", flag])
            backup.assert_not_called()
            launch.assert_not_called()

    def test_child_entry_rejects_development_settings_and_cli_override(self):
        for module, args in (("projectos.settings", ["execute"]),
                             ("test_infrastructure.settings", ["execute", "--settings=projectos.settings"])):
            with self.subTest(module=module), patch.dict(os.environ, {"DJANGO_SETTINGS_MODULE": module}), \
                 patch("sys.argv", args), patch("builtins.print"):
                self.assertEqual(execute.main(), 86)

    def test_settings_require_guarded_configuration(self):
        env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR") if key in os.environ}
        result = subprocess.run([sys.executable, "-c", "import test_infrastructure.settings"],
                                env=env, capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Missing disposable test configuration", result.stderr)

    def test_settings_use_only_guarded_values_without_network_or_docker(self):
        program = r'''
import os
from unittest.mock import patch
from test_infrastructure import guard
run = "a" * 32
pgid, mid = "b" * 64, "c" * 64
password = "d" * 64
db, user = "dp_test_" + run, "dp_user_" + run
pgname, mname = "devpulse-pg-test-" + run, "devpulse-meili-test-" + run
os.environ.update({"DJANGO_SETTINGS_MODULE": "test_infrastructure.settings", "DP_RUN_ID": run,
    "DP_CONTAINER_ID": pgid, "DP_CONTAINER_NAME": pgname, "DP_DB_NAME": db, "DP_DB_USER": user,
    "DP_DB_PASSWORD": password, "DP_DB_PORT": "55432", "DP_SERVER_ID": "123", "DP_LAUNCH_TOKEN": run,
    "DP_MEILI_ID": mid, "DP_MEILI_NAME": mname, "DP_MEILI_URL": "http://127.0.0.1:55770",
    "DP_MEILI_MASTER_KEY": "master-test", "DP_MEILI_SEARCH_KEY": "search-test",
    "DP_VERIFIED_BACKUP": "mock.dump", "DP_PG_RESTORE": "mock-restore", "SECRET_KEY": "safe-test"})
def data(cid, name, image, path, port, exposed, env):
    return {"Id": cid, "Name": "/" + name, "Mounts": [], "State": {"Running": True},
      "Config": {"Image": image, "Labels": {"devpulse.test.run": run,
                 "devpulse.test.purpose": "isolated-backend"}, "Env": env},
      "HostConfig": {"NetworkMode": "bridge", "Tmpfs": {path: "rw"}},
      "NetworkSettings": {"Ports": {exposed: [{"HostIp": "127.0.0.1", "HostPort": port}]}}}
pg = data(pgid, pgname, "postgres:16", "/var/lib/postgresql/data", "55432", "5432/tcp",
          ["POSTGRES_DB=" + db, "POSTGRES_USER=" + user, "POSTGRES_PASSWORD=" + password])
meili = data(mid, mname, "getmeili/meilisearch:latest", "/meili_data", "55770", "7700/tcp",
             ["MEILI_MASTER_KEY=master-test"])
with patch.object(guard, "inspect_container", side_effect=lambda cid: {pgid: pg, mid: meili}[cid]), \
     patch.object(guard, "verified_backup"), patch("socket.socket.connect", side_effect=AssertionError("unexpected network")):
    import test_infrastructure.settings as settings
assert settings.DATABASES["default"]["NAME"] == db
assert settings.DATABASES["default"]["USER"] == user
assert settings.DATABASES["default"]["HOST"] == "127.0.0.1"
assert settings.MEILI_URL == "http://127.0.0.1:55770"
assert settings.CLOUDINARY_API_KEY == ""
print("isolated settings verified")
'''
        env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR") if key in os.environ}
        result = subprocess.run([sys.executable, "-c", program], env=env,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertIn(b"isolated settings verified", result.stdout)

    def test_runner_rejects_database_mismatch_before_migrations(self):
        from .test_runner import DisposableRunner
        fake = MagicMock()
        fake.settings_dict = {"NAME": "projectos_db", "USER": self.user,
                              "HOST": "127.0.0.1", "PORT": "55432"}
        env = {"DP_DB_NAME": self.db, "DP_DB_USER": self.user,
               "DP_DB_PORT": "55432", "DP_RUN_ID": self.run}
        with patch.dict(os.environ, env), \
             patch("test_infrastructure.test_runner.settings", SimpleNamespace(SETTINGS_MODULE="test_infrastructure.settings")), \
             patch("test_infrastructure.test_runner.connection", fake), \
             patch("test_infrastructure.test_runner.call_command") as migrate:
            with self.assertRaises(IsolationError):
                DisposableRunner().setup_databases()
        fake.cursor.assert_not_called()
        migrate.assert_not_called()

    def test_runner_rejects_server_id_before_migrations(self):
        from .test_runner import DisposableRunner
        fake = MagicMock()
        fake.settings_dict = {"NAME": self.db, "USER": self.user,
                              "HOST": "127.0.0.1", "PORT": "55432"}
        cursor = fake.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(self.db, self.user, self.run), ("321",)]
        env = {"DP_DB_NAME": self.db, "DP_DB_USER": self.user, "DP_DB_PORT": "55432",
               "DP_RUN_ID": self.run, "DP_SERVER_ID": "123"}
        with patch.dict(os.environ, env), \
             patch("test_infrastructure.test_runner.settings", SimpleNamespace(SETTINGS_MODULE="test_infrastructure.settings")), \
             patch("test_infrastructure.test_runner.connection", fake), \
             patch("test_infrastructure.test_runner.call_command") as migrate:
            with self.assertRaises(IsolationError):
                DisposableRunner().setup_databases()
        migrate.assert_not_called()

    def test_interrupted_startup_never_cleans_up(self):
        with TemporaryDirectory() as folder, \
             patch("test_infrastructure.run.ROOT", Path(folder)), \
             patch("test_infrastructure.run.verified_backup"), \
             patch("test_infrastructure.run.cleanup") as remove:
            def interrupted(name, image, run_id, port, mount, env, record):
                record("c" * 64)
                raise KeyboardInterrupt
            with patch("test_infrastructure.run.launch", side_effect=interrupted), \
                 patch("builtins.print"):
                with self.assertRaises(KeyboardInterrupt):
                    main(["--backup", "fake.dump"])
            remove.assert_not_called()
            records = list((Path(folder) / ".test-runs").glob("*.jsonl"))
            self.assertEqual(len(records), 1)
            self.assertEqual(len(records[0].read_text().splitlines()), 2)
