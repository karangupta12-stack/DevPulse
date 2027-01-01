"""Start only labeled, loopback-bound disposable services after backup verification."""
import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .guard import (IsolationError, container_matches, docker_environment, identity,
                    inspect_container, port_binding, verified_backup, verify_server_identifier)

PG_IMAGE = "postgres:16"
SEARCH_IMAGE = "getmeili/meilisearch:latest"
ROOT = Path(__file__).resolve().parent.parent
ISOLATION_FAILURE = 86


def launch(name, image, run_id, port, mount, env, record):
    command = ["docker", "run", "--detach", "--pull=never", "--name", name,
               "--label", "devpulse.test.run=" + run_id,
               "--label", "devpulse.test.purpose=isolated-backend",
               "--publish", "127.0.0.1::" + port,
               "--tmpfs", mount, *sum((["--env", key] for key in env), []), image]
    child_env = docker_environment()
    child_env.update(env)
    result = subprocess.run(command, env=child_env, capture_output=True, timeout=60)
    if result.returncode:
        raise IsolationError(f"Container creation failed for {name}; inspect it manually")
    container_id = result.stdout.decode("ascii", errors="replace").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", container_id):
        raise IsolationError(f"Container ID was not recorded for {name}; inspect it manually")
    record(container_id)
    data = inspect_container(container_id)
    container_matches(data, run_id=run_id, name=name, container_id=container_id, image=image)
    return container_id, port_binding(data, port + "/tcp")


def cleanup(record, run_id):
    """Remove only the exact recorded container after independently inspecting it."""
    if (record["image"] == PG_IMAGE and
            (record["name"] != "devpulse-pg-test-" + run_id
             or record.get("database") != "dp_test_" + run_id)):
        raise IsolationError("Recorded PostgreSQL identity does not match the run")
    if (record["image"] == SEARCH_IMAGE and record["name"] != "devpulse-meili-test-" + run_id):
        raise IsolationError("Recorded search identity does not match the run")
    data = inspect_container(record["id"])
    container_matches(data, run_id=run_id, name=record["name"], container_id=record["id"],
                      image=record["image"], require_running=False)
    result = subprocess.run(["docker", "rm", "--force", record["id"]],
                            capture_output=True, timeout=30, env=docker_environment())
    if result.returncode or result.stdout.decode("ascii", "replace").strip() != record["id"]:
        raise IsolationError("Container cleanup could not be confirmed")


def search_key(port, master):
    url = f"http://127.0.0.1:{port}/keys"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(60):
        try:
            request = urllib.request.Request(url, headers={"Authorization": "Bearer " + master})
            with opener.open(request, timeout=2) as response:
                data = json.load(response)
            return next(item["key"] for item in data["results"] if item["actions"] == ["search"])
        except (OSError, ValueError, KeyError, StopIteration):
            time.sleep(1)
    raise IsolationError("Disposable search service did not become ready")


def wait_postgres(port, database, user, password, run_id, container_id):
    import psycopg2
    for _ in range(60):
        try:
            with psycopg2.connect(host="127.0.0.1", port=port, dbname=database,
                                  user=user, password=password, connect_timeout=2) as conn:
                with conn.cursor() as cursor:
                    cursor.execute("SELECT current_database(), current_user, %s", [run_id])
                    from .guard import verify_query
                    verify_query(cursor.fetchone(), database, user, run_id)
                    cursor.execute("SELECT system_identifier::text FROM pg_control_system()")
                    identifier = cursor.fetchone()[0]
                    env = docker_environment()
                    env["PGPASSWORD"] = password
                    result = subprocess.run(
                        ["docker", "exec", "--env", "PGPASSWORD", container_id, "psql", "-U", user,
                         "-d", database, "-X", "-A", "-t", "-c",
                         "SELECT system_identifier::text FROM pg_control_system()"],
                        capture_output=True, env=env, timeout=15, check=False,
                    )
                    if result.returncode:
                        raise IsolationError("Cannot verify the container's PostgreSQL identity")
                    verify_server_identifier(identifier, result.stdout.decode("ascii").strip())
                    return identifier
        except psycopg2.OperationalError:
            time.sleep(1)
    raise IsolationError("Disposable PostgreSQL did not become ready")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", required=True, help="Completed PostgreSQL custom-format backup archive")
    parser.add_argument("--pg-restore", default="pg_restore", help="Path to pg_restore")
    parser.add_argument("labels", nargs="*", help="Optional Django test labels")
    args = parser.parse_args(argv)
    if any(not re.fullmatch(r"[A-Za-z0-9_.]+", label) for label in args.labels):
        raise IsolationError("Invalid test label or unsupported test option")
    # This gate runs before Docker or PostgreSQL are touched.
    backup = verified_backup(args.backup, args.pg_restore)
    run_id = secrets.token_hex(16)
    pg_name = "devpulse-pg-test-" + run_id
    meili_name = "devpulse-meili-test-" + run_id
    database = "dp_test_" + run_id
    user = "dp_user_" + run_id
    password = secrets.token_hex(32)
    master = secrets.token_hex(32)
    identity(run_id, pg_name, database, user, password)
    records = []
    completed = False
    run_dir = ROOT / ".test-runs"
    run_dir.mkdir(exist_ok=True)
    manifest = run_dir / (run_id + ".jsonl")
    with manifest.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps({"run_id": run_id, "database": database,
                                 "postgres": pg_name, "search": meili_name}) + "\n")
        stream.flush()
        os.fsync(stream.fileno())

    def record_container(name, image, container_id, database_name=None):
        record = {"id": container_id, "name": name, "image": image}
        if database_name:
            record["database"] = database_name
        records.append(record)
        with manifest.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    print(f"Disposable run {run_id}; identity record {manifest}", flush=True)
    try:
        pg_id, pg_port = launch(pg_name, PG_IMAGE, run_id, "5432",
                                "/var/lib/postgresql/data:rw,nosuid,size=512m",
                                {"POSTGRES_DB": database, "POSTGRES_USER": user,
                                 "POSTGRES_PASSWORD": password},
                                lambda cid: record_container(pg_name, PG_IMAGE, cid, database))
        search_id, search_port = launch(meili_name, SEARCH_IMAGE, run_id, "7700",
                                        "/meili_data:rw,nosuid,size=256m",
                                        {"MEILI_MASTER_KEY": master, "MEILI_NO_ANALYTICS": "true"},
                                        lambda cid: record_container(meili_name, SEARCH_IMAGE, cid))
        server_identifier = wait_postgres(pg_port, database, user, password, run_id, pg_id)
        restricted_key = search_key(search_port, master)
        # The child receives no environment variables or .env values from development.
        allowed = ("SystemRoot", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP")
        env = {key: os.environ[key] for key in allowed if key in os.environ}
        env.update({"DJANGO_SETTINGS_MODULE": "test_infrastructure.settings",
                    "DP_RUN_ID": run_id, "DP_CONTAINER_ID": pg_id, "DP_CONTAINER_NAME": pg_name,
                    "DP_DB_NAME": database, "DP_DB_USER": user, "DP_DB_PASSWORD": password,
                    "DP_DB_PORT": str(pg_port), "DP_SERVER_ID": server_identifier, "DP_LAUNCH_TOKEN": run_id,
                    "DP_MEILI_ID": search_id, "DP_MEILI_NAME": meili_name,
                    "DP_MEILI_URL": f"http://127.0.0.1:{search_port}",
                    "DP_MEILI_MASTER_KEY": master, "DP_MEILI_SEARCH_KEY": restricted_key,
                    "DP_VERIFIED_BACKUP": str(backup), "DP_PG_RESTORE": args.pg_restore,
                    "SECRET_KEY": secrets.token_hex(32), "MEILI_ENABLED": "true",
                    "RUN_CLOUDINARY_INTEGRATION_TESTS": "0"})
        print(f"Disposable run {run_id}, database {database}", flush=True)
        result = subprocess.run([sys.executable, "-m", "test_infrastructure.execute", *args.labels],
                                cwd=ROOT, env=env)
        if result.returncode == ISOLATION_FAILURE or result.returncode < 0 or result.returncode == 3221225786:
            raise IsolationError("Test process stopped or reported an isolation failure")
        completed = True
        return result.returncode
    except KeyboardInterrupt:
        print("Interrupted. Containers were left for verified manual recovery.", file=sys.stderr)
        raise
    finally:
        if completed:
            for record in reversed(records):
                cleanup(record, run_id)
        else:
            # Never infer an ID or remove a container when startup or ownership is uncertain.
            for record in records:
                print(f"Retained container {record['name']} ({record['id']})", file=sys.stderr)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (IsolationError, OSError, subprocess.SubprocessError) as exc:
        print(f"Isolated test run stopped: {exc}", file=sys.stderr)
        sys.exit(2)
