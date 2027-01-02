"""Standalone child entry point. Apply hard limits before reading stdin."""
import os
import sys

if __name__ == "__main__":
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from security_scanner.limits import CPU_SECONDS, MAX_BYTES, MAX_DEPTH, MAX_FINDINGS, MAX_NODES, MEMORY_BYTES


def windows_limits():
    import ctypes as c
    from ctypes import wintypes as w

    class Basic(c.Structure):
        _fields_ = [
            ("process_time", c.c_int64), ("job_time", c.c_int64), ("flags", w.DWORD),
            ("minimum", c.c_size_t), ("maximum", c.c_size_t), ("active", w.DWORD),
            ("affinity", c.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD),
        ]

    class Extended(c.Structure):
        _fields_ = [
            ("basic", Basic), ("io_counters", c.c_uint64 * 6),
            ("process_memory", c.c_size_t), ("job_memory", c.c_size_t),
            ("peak_process", c.c_size_t), ("peak_job", c.c_size_t),
        ]

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.GetCurrentProcess.restype = w.HANDLE
    job = kernel.CreateJobObjectW(None, None)
    info = Extended()
    info.basic.flags = 0x2 | 0x100 | 0x2000  # PROCESS_TIME | PROCESS_MEMORY | KILL_ON_JOB_CLOSE
    info.basic.process_time = CPU_SECONDS * 10_000_000
    info.process_memory = MEMORY_BYTES
    # Keep the unnamed job handle alive until this process exits.
    if not (job and kernel.SetInformationJobObject(job, 9, c.byref(info), c.sizeof(info))
            and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        raise OSError


def restrict():
    if os.name == "nt":
        windows_limits()
    else:
        import resource

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
        resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))


def parse_tree_sitter(language, package_dir, detect=False):
    # Only fixed package names from the application interpreter's installation
    # directory are loaded. No site initialization, .pth files or source paths.
    import importlib.util

    def load(name):
        directory = os.path.join(package_dir, name)
        spec = importlib.util.spec_from_file_location(
            name, os.path.join(directory, '__init__.py'),
            submodule_search_locations=[directory],
        )
        if spec is None or spec.loader is None:
            raise ImportError
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    binding = load('tree_sitter')
    if language == 'java':
        capsule = load('tree_sitter_java').language()
    elif language in ('javascript', 'jsx'):
        capsule = load('tree_sitter_javascript').language()
    else:
        grammar = load('tree_sitter_typescript')
        capsule = grammar.language_typescript() if language == 'typescript' else grammar.language_tsx()
    parser = binding.Parser(binding.Language(capsule))
    if detect:
        import json
        if language == 'java':
            from security_scanner.java_rules import Detector
        else:
            from security_scanner.javascript_rules import Detector
    raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    if not 0 < len(raw) <= MAX_BYTES:
        return 2
    try:
        raw.decode('utf-8-sig')
        tree = parser.parse(raw)
        root = tree.root_node
        if root.has_error or not any(child.type not in ('comment', 'line_comment', 'block_comment')
                                     for child in root.named_children):
            return 2
        cursor = root.walk()
        detector = Detector(raw) if detect else None
        depth = 1
        count = 0
        while True:
            count += 1
            if count > MAX_NODES or depth > MAX_DEPTH:
                return 3
            if detector:
                detector.visit(cursor.node)
            if cursor.goto_first_child():
                depth += 1
                continue
            while not cursor.goto_next_sibling():
                if not cursor.goto_parent():
                    if detect:
                        keys = sorted(detector.matches)[:MAX_FINDINGS + 1]
                        print(json.dumps([(line, rule, 0, (line, rule) in detector.repeated)
                                          for line, rule in keys]))
                    else:
                        print('{"parsed":true}')
                    return 0
                depth -= 1
    except UnicodeError:
        return 2
    except (MemoryError, RecursionError, OverflowError):
        return 3


def main():
    try:
        restrict()
    except Exception:
        return 4
    if len(sys.argv) != 1:
        if (len(sys.argv) not in (3, 4) or sys.argv[1] not in ('javascript', 'jsx', 'typescript', 'tsx', 'java')
                or len(sys.argv) == 4 and sys.argv[3] != 'detect'):
            return 4
        try:
            return parse_tree_sitter(sys.argv[1], sys.argv[2], len(sys.argv) == 4)
        except Exception:
            return 4
    import ast
    import json
    from security_scanner.rules import Detector

    raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    if not 0 < len(raw) <= MAX_BYTES:
        return 2
    try:
        # A Unicode string avoids Python's source encoding cookie codec lookup.
        tree = ast.parse(raw.decode("utf-8-sig"))
        if not tree.body:
            return 2
        pending = [(tree, 1)]
        count = 0
        while pending:
            node, depth = pending.pop()
            count += 1
            if count > MAX_NODES or depth > MAX_DEPTH:
                return 3
            pending.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
        detector = Detector()
        detector.visit(tree)
        # One extra result tells the parent whether the report was truncated.
        keys = sorted(detector.matches)[:MAX_FINDINGS + 1]
        print(json.dumps([
            (line, rule, detector.matches[line, rule], (line, rule) in detector.repeated)
            for line, rule in keys
        ]))
    except (SyntaxError, ValueError, UnicodeError):
        return 2
    except (RecursionError, MemoryError, OverflowError):
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
