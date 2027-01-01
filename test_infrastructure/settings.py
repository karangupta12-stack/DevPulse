"""Settings loaded only by the guarded disposable-container test launcher."""
import os
import sys

from test_infrastructure.guard import (IsolationError, identity, inspect_container,
                                       container_matches, port_binding, verified_backup)

required = ("DP_RUN_ID", "DP_CONTAINER_NAME", "DP_DB_NAME", "DP_DB_USER",
            "DP_DB_PASSWORD", "DP_DB_PORT", "DP_CONTAINER_ID", "DP_MEILI_URL",
            "DP_MEILI_MASTER_KEY", "DP_MEILI_SEARCH_KEY", "DP_LAUNCH_TOKEN",
            "DP_MEILI_ID", "DP_MEILI_NAME", "DP_SERVER_ID", "DP_VERIFIED_BACKUP", "DP_PG_RESTORE")
if any(not os.environ.get(key) for key in required):
    raise IsolationError("Missing disposable test configuration")
identity(*(os.environ[key] for key in required[:5]))
verified_backup(os.environ["DP_VERIFIED_BACKUP"], os.environ["DP_PG_RESTORE"])
run_id = os.environ["DP_RUN_ID"]
if os.environ["DP_LAUNCH_TOKEN"] != run_id:
    raise IsolationError("Invalid launch token")
pg = inspect_container(os.environ["DP_CONTAINER_ID"])
container_matches(pg, run_id=run_id, name=os.environ["DP_CONTAINER_NAME"],
                  container_id=os.environ["DP_CONTAINER_ID"], image="postgres:16")
if str(port_binding(pg, "5432/tcp")) != os.environ["DP_DB_PORT"]:
    raise IsolationError("PostgreSQL port does not match recorded container")
env = set((pg.get("Config") or {}).get("Env") or [])
if not {"POSTGRES_DB=" + os.environ["DP_DB_NAME"],
        "POSTGRES_USER=" + os.environ["DP_DB_USER"],
        "POSTGRES_PASSWORD=" + os.environ["DP_DB_PASSWORD"]}.issubset(env):
    raise IsolationError("PostgreSQL container identity does not match")
if os.environ["DP_MEILI_NAME"] != "devpulse-meili-test-" + run_id:
    raise IsolationError("Invalid search container name")
meili = inspect_container(os.environ["DP_MEILI_ID"])
container_matches(meili, run_id=run_id, name=os.environ["DP_MEILI_NAME"],
                  container_id=os.environ["DP_MEILI_ID"], image="getmeili/meilisearch:latest")
if os.environ["DP_MEILI_URL"] != "http://127.0.0.1:" + str(port_binding(meili, "7700/tcp")):
    raise IsolationError("Search port does not match recorded container")
if ("MEILI_MASTER_KEY=" + os.environ["DP_MEILI_MASTER_KEY"] not in
        ((meili.get("Config") or {}).get("Env") or [])
        or os.environ["DP_MEILI_MASTER_KEY"] == os.environ["DP_MEILI_SEARCH_KEY"]):
    raise IsolationError("Search credentials do not match the disposable container")
if "projectos.settings" in sys.modules:
    raise IsolationError("Project settings were loaded before isolation settings")

os.environ.update({"DB_NAME": os.environ["DP_DB_NAME"], "DB_USER": os.environ["DP_DB_USER"],
                   "DB_PASSWORD": os.environ["DP_DB_PASSWORD"], "DB_HOST": "127.0.0.1",
                   "DB_PORT": os.environ["DP_DB_PORT"], "MEILI_ENABLED": "true",
                   "MEILI_URL": os.environ["DP_MEILI_URL"],
                   "MEILI_MASTER_KEY": os.environ["DP_MEILI_MASTER_KEY"],
                   "MEILI_SEARCH_KEY": os.environ["DP_MEILI_SEARCH_KEY"]})

# Use only the cleaned launcher environment. Never let decouple read .env.
import decouple
original_config = decouple.config
decouple.config = decouple.Config({})
try:
    from projectos.settings import *  # noqa: F403,F401
finally:
    decouple.config = original_config

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["DP_DB_NAME"],
        "USER": os.environ["DP_DB_USER"],
        "PASSWORD": os.environ["DP_DB_PASSWORD"],
        "HOST": "127.0.0.1",
        "PORT": os.environ["DP_DB_PORT"],
        "TEST": {"NAME": os.environ["DP_DB_NAME"]},
    }
}
TEST_RUNNER = "test_infrastructure.test_runner.DisposableRunner"
MEILI_ENABLED = True
MEILI_URL = os.environ["DP_MEILI_URL"]
MEILI_MASTER_KEY = os.environ["DP_MEILI_MASTER_KEY"]
MEILI_SEARCH_KEY = os.environ["DP_MEILI_SEARCH_KEY"]
