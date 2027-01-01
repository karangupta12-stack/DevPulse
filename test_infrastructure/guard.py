"""Pure checks used before any disposable test service is trusted."""
import os
import re
from pathlib import Path
import subprocess
import json


class IsolationError(RuntimeError):
    pass


def docker_environment():
    # Use the local default context and never pass application secrets to Docker.
    names = ("SystemRoot", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP",
             "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA")
    env = {key: os.environ[key] for key in names if key in os.environ}
    env["DOCKER_CONTEXT"] = "default"
    return env


def identity(run_id, container_name, database, username, password):
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise IsolationError("Invalid run identity")
    if container_name != "devpulse-pg-test-" + run_id:
        raise IsolationError("Unexpected container name")
    if database != "dp_test_" + run_id or username != "dp_user_" + run_id:
        raise IsolationError("Unexpected database identity")
    if not isinstance(password, str) or not re.fullmatch(r"[0-9a-f]{64}", password):
        raise IsolationError("Invalid disposable password")


def container_matches(data, *, run_id, name, container_id, image, require_running=True):
    if not re.fullmatch(r"[0-9a-f]{64}", container_id):
        raise IsolationError("Invalid recorded container ID")
    if not isinstance(data, dict):
        raise IsolationError("Invalid Docker inspection")
    config = data.get("Config") or {}
    labels = config.get("Labels") or {}
    mounts = data.get("Mounts")
    host_config = data.get("HostConfig") or {}
    temp_path = {"postgres:16": "/var/lib/postgresql/data",
                 "getmeili/meilisearch:latest": "/meili_data"}.get(image)
    if (not isinstance(mounts, list) or data.get("Id") != container_id or data.get("Name") != "/" + name
            or config.get("Image") != image
            or labels.get("devpulse.test.run") != run_id
            or labels.get("devpulse.test.purpose") != "isolated-backend"
            or any(not isinstance(mount, dict) or mount.get("Type") != "tmpfs" for mount in mounts)
            or host_config.get("NetworkMode") not in {"default", "bridge"}
            or host_config.get("Privileged")
            or not temp_path or temp_path not in (host_config.get("Tmpfs") or {})):
        raise IsolationError("Container ownership or isolation mismatch")
    if require_running and not (data.get("State") or {}).get("Running"):
        raise IsolationError("Disposable container is not running")


def port_binding(data, container_port):
    ports = (data.get("NetworkSettings") or {}).get("Ports") or {}
    if any(name != container_port and value for name, value in ports.items()):
        raise IsolationError("Unexpected published container port")
    binding = ports.get(container_port)
    if not isinstance(binding, list) or len(binding) != 1:
        raise IsolationError("Expected a single loopback port binding")
    item = binding[0]
    if item.get("HostIp") != "127.0.0.1":
        raise IsolationError("Port is not loopback-only")
    try:
        port = int(item["HostPort"])
    except (KeyError, TypeError, ValueError):
        raise IsolationError("Invalid bound port") from None
    if not 1024 <= port <= 65535 or port in (5432, 7700):
        raise IsolationError("Unsafe bound port")
    return port


def verify_query(row, database, username, marker):
    if tuple(row or ()) != (database, username, marker):
        raise IsolationError("PostgreSQL identity verification failed")


def verify_server_identifier(client_identifier, container_identifier):
    if (not isinstance(client_identifier, str) or not re.fullmatch(r"[0-9]{1,20}", client_identifier)
            or client_identifier != container_identifier):
        raise IsolationError("Connected PostgreSQL server is not the recorded container")


def verified_backup(path, pg_restore="pg_restore"):
    """Check a local PostgreSQL archive catalog without connecting to a server."""
    archive = Path(path).resolve(strict=True)
    if not archive.is_file() or archive.stat().st_size < 64:
        raise IsolationError("Backup archive is missing or empty")
    before = archive.stat()
    def run_restore(arguments, timeout):
        if pg_restore == "docker":
            # Run the PostgreSQL client only. It has no network or persistent mounts.
            command = ["docker", "run", "--rm", "--interactive", "--network", "none",
                       "--pull=never", "--read-only", "--tmpfs",
                       "/var/lib/postgresql/data:rw,nosuid,size=32m", "postgres:16",
                       "pg_restore", *arguments]
            with archive.open("rb") as source:
                return subprocess.run(command, stdin=source, capture_output=True,
                                      timeout=timeout, check=False, env=docker_environment())
        return subprocess.run([pg_restore, *arguments, str(archive)], capture_output=True,
                              timeout=timeout, check=False)

    try:
        result = run_restore(["--list"], 60)
    except (OSError, subprocess.TimeoutExpired):
        raise IsolationError("Cannot verify backup with pg_restore --list") from None
    # The catalog header records the source database. Do not print its contents.
    if (result.returncode or not re.search(rb"(?m)^;[ \t]*dbname:[ \t]*projectos_db[ \t]*\r?$", result.stdout)
            or b"TABLE DATA" not in result.stdout):
        raise IsolationError("Backup catalog does not confirm projectos_db table data")
    try:
        # Generate the complete restore script to the null device. No SQL is executed.
        restore = run_restore(["--file", "/dev/null" if pg_restore == "docker" else os.devnull], 300)
    except (OSError, subprocess.TimeoutExpired):
        raise IsolationError("Cannot verify the complete backup archive") from None
    after = archive.stat()
    if (restore.returncode or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns):
        raise IsolationError("Backup is incomplete, changed during verification, or unreadable")
    return archive


def inspect_container(container_id):
    if not re.fullmatch(r"[0-9a-f]{64}", container_id):
        raise IsolationError("Invalid recorded container ID")
    try:
        result = subprocess.run(["docker", "inspect", container_id], capture_output=True,
                                timeout=15, check=False, env=docker_environment())
        if result.returncode:
            raise IsolationError("Cannot inspect recorded container")
        data = json.loads(result.stdout)
        if not isinstance(data, list) or len(data) != 1:
            raise IsolationError("Unexpected Docker inspection result")
        return data[0]
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise IsolationError("Cannot inspect recorded container") from None
