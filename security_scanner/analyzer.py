"""Only a bounded list of known rules, variants and line numbers crosses back."""
import json
import os
import subprocess
import sys
import sysconfig
import threading
import time
import signal
from contextvars import ContextVar
from dataclasses import asdict
from pathlib import Path

from .catalog import RULES, redacted_snippet
from .languages import rules_for
from .limits import MAX_BYTES, MAX_FINDINGS, WALL_SECONDS


class InvalidSource(Exception):
    pass


class AnalysisLimit(Exception):
    pass


class AnalyzerUnavailable(Exception):
    pass


OUTPUT_LIMIT = 8192
worker_reaped = ContextVar("security_scan_worker_reaped", default=None)


def parse_syntax(source, language):
    """Internal parser check only. It does not produce security findings."""
    if language not in ('javascript', 'jsx', 'typescript', 'tsx', 'java') or not 0 < len(source) <= MAX_BYTES:
        raise InvalidSource
    executable = sys._base_executable if os.name == 'nt' else sys.executable
    worker = Path(__file__).with_name('worker.py').resolve()
    package_dir = str(Path(sysconfig.get_path('purelib')).resolve())
    result = _run_worker([executable, '-I', '-S', '-B', '-W', 'ignore', str(worker),
                          language, package_dir], source=source, timeout=WALL_SECONDS,
                         cwd=worker.parent,
                         env={k: os.environ[k] for k in ('SystemRoot', 'WINDIR') if k in os.environ})
    if result.returncode == 2:
        raise InvalidSource
    if result.returncode == 3 or result.returncode < 0:
        raise AnalysisLimit
    if result.returncode or result.stdout.strip() != b'{"parsed":true}':
        raise AnalyzerUnavailable


def analyze_javascript(source, language):
    if language not in ('javascript', 'jsx', 'typescript', 'tsx'):
        raise InvalidSource
    return analyze_tree(source, language)


def analyze_tree(source, language):
    if language not in ('javascript', 'jsx', 'typescript', 'tsx', 'java') or not 0 < len(source) <= MAX_BYTES:
        raise InvalidSource
    rules = rules_for(language)
    executable = sys._base_executable if os.name == 'nt' else sys.executable
    worker = Path(__file__).with_name('worker.py').resolve()
    package_dir = str(Path(sysconfig.get_path('purelib')).resolve())
    result = _run_worker([executable, '-I', '-S', '-B', '-W', 'ignore', str(worker),
                          language, package_dir, 'detect'], source=source, timeout=WALL_SECONDS,
                         cwd=worker.parent,
                         env={k: os.environ[k] for k in ('SystemRoot', 'WINDIR') if k in os.environ})
    if result.returncode == 2:
        raise InvalidSource
    if result.returncode == 3 or result.returncode < 0:
        raise AnalysisLimit
    if result.returncode:
        raise AnalyzerUnavailable
    try:
        matches = json.loads(result.stdout)
        if not isinstance(matches, list) or len(matches) > MAX_FINDINGS + 1:
            raise ValueError
        rows = []
        seen = set()
        lines = source.count(b'\n') + 1
        for match in matches:
            if not isinstance(match, list):
                raise ValueError
            line, rule, variant, repeated = match
            if (type(line) is not int or not 1 <= line <= lines
                    or rule not in rules or type(variant) is not int or variant != 0
                    or type(repeated) is not bool or (line, rule) in seen):
                raise ValueError
            seen.add((line, rule))
            rows.append(dict(ambiguous=repeated, line_number=line, rule_id=rule, **asdict(rules[rule])))
    except (ValueError, KeyError, TypeError, RecursionError):
        raise AnalyzerUnavailable from None
    return rows[:MAX_FINDINGS], len(rows) > MAX_FINDINGS


def _run_worker(command, *, source, cwd, env, timeout):
    """Run a worker with bounded pipe reads and a single monotonic deadline."""
    deadline = time.monotonic() + timeout
    state = {"process": None, "abandoned": False, "error": None}
    lock = threading.Lock()
    started = threading.Event()
    done = threading.Event()
    overflow = threading.Event()
    output = bytearray()
    reaped = worker_reaped.get()
    if reaped is not None:
        reaped.clear()

    def terminate(process):
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            elif process.poll() is None:
                process.kill()
        except (ProcessLookupError, PermissionError):
            pass

    def launch():
        try:
            process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, cwd=cwd, env=env, bufsize=0,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                start_new_session=os.name == "posix",
            )
            with lock:
                state["process"] = process
                abandoned = state["abandoned"]
            if abandoned:
                terminate(process)
                process.wait()
                if reaped is not None:
                    reaped.set()
        except OSError as exc:
            state["error"] = exc
            if state["process"] is None and reaped is not None:
                reaped.set()
        finally:
            started.set()

    def write_input(process):
        try:
            view = memoryview(source)
            while view:
                written = process.stdin.write(view)
                if not written:
                    break
                view = view[written:]
        except (BrokenPipeError, OSError, ValueError):
            pass
        finally:
            process.stdin.close()

    def read_output(process):
        try:
            while True:
                chunk = process.stdout.read(min(4096, OUTPUT_LIMIT + 1 - len(output)))
                if not chunk:
                    break
                output.extend(chunk)
                if len(output) > OUTPUT_LIMIT:
                    overflow.set()
                    terminate(process)
                    break
        except (OSError, ValueError):
            pass
        finally:
            done.set()

    process = None
    threading.Thread(target=launch, daemon=True).start()
    try:
        if not started.wait(max(0, deadline - time.monotonic())):
            raise AnalysisLimit
        if state["error"]:
            raise AnalyzerUnavailable
        process = state["process"]
        threading.Thread(target=write_input, args=(process,), daemon=True).start()
        threading.Thread(target=read_output, args=(process,), daemon=True).start()
        if not done.wait(max(0, deadline - time.monotonic())):
            raise AnalysisLimit
        if overflow.is_set():
            raise AnalyzerUnavailable
        try:
            process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise AnalysisLimit from None
        return subprocess.CompletedProcess(command, process.returncode, bytes(output))
    finally:
        with lock:
            state["abandoned"] = True
            process = state["process"]
        if process is not None:
            terminate(process)
            try:
                process.wait(timeout=max(0, deadline - time.monotonic()))
                if reaped is not None:
                    reaped.set()
            except subprocess.TimeoutExpired:
                # Do not extend the response deadline while the OS completes kill.
                def reap():
                    process.wait()
                    if reaped is not None:
                        reaped.set()
                threading.Thread(target=reap, daemon=True).start()


def analyze(source):
    if not 0 < len(source) <= MAX_BYTES:
        raise InvalidSource
    # On Windows target the interpreter directly so timeouts kill the worker
    # itself, even when Django runs through the virtualenv launcher.
    executable = sys._base_executable if os.name == "nt" else sys.executable
    worker = Path(__file__).with_name("worker.py").resolve()
    try:
        result = _run_worker(
            [executable, "-I", "-S", "-B", "-W", "ignore", str(worker)],
            source=source, timeout=WALL_SECONDS, cwd=worker.parent,
            env={k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ},
        )
    except subprocess.TimeoutExpired:
        raise AnalysisLimit from None
    except OSError:
        raise AnalyzerUnavailable from None
    if result.returncode == 2:
        raise InvalidSource
    if result.returncode == 3 or result.returncode < 0:
        raise AnalysisLimit
    if result.returncode or len(result.stdout) > 8192:
        raise AnalyzerUnavailable
    try:
        matches = json.loads(result.stdout)
        if not isinstance(matches, list) or len(matches) > MAX_FINDINGS + 1:
            raise ValueError
        rows = []
        for match in matches:
            if not isinstance(match, list):
                raise ValueError
            line, rule, variant, repeated = match
            if type(repeated) is not bool:
                raise ValueError
            if type(line) is not int or not 1 <= line <= len(source) or rule not in RULES:
                raise ValueError
            row = dict(ambiguous=repeated, line_number=line, rule_id=rule, **asdict(RULES[rule]))
            row["snippet"] = redacted_snippet(rule, variant)
            rows.append(row)
    except (ValueError, KeyError, TypeError, RecursionError):
        raise AnalyzerUnavailable from None
    return rows[:MAX_FINDINGS], len(rows) > MAX_FINDINGS
