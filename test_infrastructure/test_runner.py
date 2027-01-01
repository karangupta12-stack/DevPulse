"""Use a verified precreated container database. Never invoke Django DB teardown."""
import os

from django.core.management import call_command
from django.conf import settings
from django.db import connection
from django.test.runner import DiscoverRunner

from .guard import IsolationError, verify_query, verify_server_identifier


class DisposableRunner(DiscoverRunner):
    def setup_databases(self, **kwargs):
        if settings.SETTINGS_MODULE != "test_infrastructure.settings":
            raise IsolationError("Disposable settings are required")
        expected = os.environ["DP_DB_NAME"]
        user = os.environ["DP_DB_USER"]
        run_id = os.environ["DP_RUN_ID"]
        db = connection.settings_dict
        if (db["NAME"] != expected or db["USER"] != user or db["HOST"] != "127.0.0.1"
                or str(db["PORT"]) != os.environ["DP_DB_PORT"]):
            raise IsolationError("Database settings do not match the disposable identity")
        # Force a new connection and verify its identity before migrations or tests.
        connection.close()
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user, %s", [run_id])
            verify_query(cursor.fetchone(), expected, user, run_id)
            cursor.execute("SELECT system_identifier::text FROM pg_control_system()")
            verify_server_identifier(cursor.fetchone()[0], os.environ["DP_SERVER_ID"])
        from search.client import configure_index, is_available
        if not is_available() or not configure_index():
            raise IsolationError("Disposable Meilisearch is unavailable")
        call_command("migrate", verbosity=self.verbosity, interactive=False, database="default")
        return []

    def teardown_databases(self, old_config, **kwargs):
        # Container teardown is exclusively the launcher's responsibility.
        connection.close()
