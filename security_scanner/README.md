# Project security scans

This synchronous API reports **potential issues** in one Python file. A reviewer
must establish whether a finding is exploitable. An empty report does not prove
safety. The scanner never runs the submitted program, imports its modules or
asks an external model to analyze it.

## HTTP API

Use the existing bearer token and a project UUID. The collection path is
`/api/projects/{project_id}/security-scans/`. Append `{scan_id}/` for an item.

| Method | Path | Access | Result |
| --- | --- | --- | --- |
| POST | Collection | Owner, admin, member | 201 with report |
| GET | Collection | All four workspace roles | 200 with count, page, page_size and results |
| GET | Item | All four workspace roles | 200 with report |
| DELETE | Item | Owner, admin | 204, including removal of findings |

Submit `application/json` with `{"code":"print(42)","language":"python"}`.
The language defaults to Python. Alternatively send `multipart/form-data`
with exactly one `file` part named with a lowercase `.py` extension. The byte
limit is 204,800 after JSON decoding. Uploads must be UTF-8. Empty files,
comments alone, binary control characters and invalid Python syntax are rejected.
POST accepts no metadata such as project or user IDs from the body.

Lists use one-based `page` and `page_size` (default 20, capped at 50), newest
first with UUID as a tie breaker. Lists omit findings. Reports include one-based
line numbers, rule IDs, severity, confidence, CWE, OWASP Top 10 (2021),
plain-text redacted snippets, explanations and suggested fixes. Severity estimates
impact and confidence estimates the pattern match. Both are qualitative.
Display strings as text. The API generates no HTML or Markdown.

Non-members and missing projects return 404. A scan UUID belonging to another
project also returns 404 on an authorized lookup. Missing authentication returns
401 and disallowed roles return 403. Other responses include 400 for malformed
input, 409 for project capacity, 413 for size, 415 for unsupported types,
422 for detected analysis limits, 429 for throttling and 503 for unavailable
analysis or audit storage. An abrupt worker exit, including a Windows Job
Object termination, can also return 503.

## Detection scope

| Category | Rule | Examples of patterns reviewed |
| --- | --- | --- |
| SQL injection | PY-SQL | Formatted queries in execute, raw and related calls |
| Insecure authentication and authorization | PY-AUTH, PY-PASSWORD | Empty or AllowAny permission policies and direct password comparisons |
| Hardcoded secrets | PY-SECRET | Credential-like assignments, dictionary entries and keyword arguments with literal values |
| Weak cryptography | PY-HASH | hashlib MD5 and SHA-1 without an explicit non-security flag |
| CSRF | PY-CSRF | Django csrf_exempt decorators and calls |
| JWT security | PY-JWT | Disabled signature verification and unsigned algorithm selections |
| Insecure configuration | PY-CONFIG | Debug mode, wildcard hosts and disabled secure cookie flags |
| Unsafe code execution | PY-EXEC | eval and exec calls |
| Command injection | PY-CMD | Dynamic shell arguments including subprocess with shell enabled |
| Unsafe deserialization | PY-DESERIALIZE | Pickle-like loaders and YAML loaders without a recognized safe loader |
| XSS | PY-XSS | Dynamic HTML marked safe or returned without recognized escaping |
| SSRF | PY-SSRF | Dynamic destinations in common HTTP clients |
| Path traversal | PY-PATH | Dynamic file paths passed to open or send_file |

The detector uses Python AST syntax, simple import aliases and limited single
assignment tracking. It does not validate runtime permissions, resolve arbitrary
types, follow control flow or propagate trust across functions or files. Shadowed
names, custom wrappers, indirect calls and dynamically generated settings can
hide issues. Public endpoints, test credentials, non-security checksums and
validated dynamic values can produce false positives. Python's AST parser does
not check every constraint enforced during compilation or execution.

The [OWASP categories](https://owasp.org/Top10/2021/) and
[CWE identifiers](https://cwe.mitre.org/) are classification guidance.
The scanner is not a compliance assessment.

## Operational limits and retention

- A fresh isolated interpreter receives UTF-8 over stdin. It applies a Windows
  Job Object or POSIX resource limits before reading the source. Budgets are
  128 MiB, 2 CPU seconds and a 4-second parent timeout. The Windows
  [process time limit](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information)
  counts user-mode time. Startup fails closed if OS restrictions cannot be
  installed. The tree budget is 40,000 nodes and
  depth 100. These controls limit parser resource use. They do not provide
  a network or filesystem sandbox for arbitrary program execution.
  Worker stdout is capped at 8,192 bytes while reading. A monotonic deadline
  covers startup, pipe I/O and waiting. On expiry the parent requests process
  termination and may complete reaping in a background thread. An operating
  system process creation call already in progress cannot be cancelled, so a
  late-starting child is terminated when creation returns. Windows uses a
  worker-owned kill-on-close Job Object. This does not establish parent-crash
  cleanup. POSIX uses a separate process session and group termination. POSIX
  behavior and shutdown or cancellation guarantees have not been verified.
- Only line numbers, recognized rule IDs and numeric operation variants return
  from the worker. The server reconstructs snippets from trusted templates.
  User-defined names, literals, comments, filenames, paths, parser messages
  and full source are excluded from database rows and audit events.
- Each project retains up to 100 scans until deletion. The server rechecks
  permissions and quota under database locks. Each report retains at most
  100 distinct line and rule combinations, ordered by line then rule.
  When more matches exist, `truncated` is true and `finding_count` counts
  retained findings. Creation and deletion each commit with a workspace
  audit event containing IDs and empty details.
- Per-user DRF budgets are 60 reads and 10 writes per minute across projects.
  The default Django memory cache is process-local. Use a shared cache and
  ingress rate limits for multi-worker deployments. Keep request body logging
  and disk buffering disabled at upstream proxies, set a request limit that
  accommodates escaped JSON, and disable Django debug output in production.
  The scanner caps the request envelope at 1,232,896 bytes, including framing.
- PostgreSQL serializes admissions with a transaction advisory lock. The
  `SECURITY_SCAN_GLOBAL_LIMIT` and `SECURITY_SCAN_USER_LIMIT` Django settings
  default to 2 and 1. Capacity rejection returns 429 and `Retry-After: 5`.
  An ownership token identifies each stored permit. Permits do not expire.
  Worker termination and reaping must complete before release. Failed cleanup
  or database access leaves the permit in place and fails closed.

  After a process crash, stop scan traffic and all application workers on every
  host. Confirm that no scanner worker or descendant remains on any host before
  removing abandoned rows from `security_scanner_scanpermit` under operator
  supervision. Verify the permit tokens to remove and restart service only
  after confirming the worker inventory. Do not use permit age as evidence of
  process termination. POSIX process-group behavior and parent-crash cleanup
  remain production release gates until verified on the target deployment.

## Mandatory roadmap

Markdown and PDF export, Kanban remediation tasks, rescan, optional AI
explanations, JavaScript/TypeScript and Java support remain future work.
Rescans will need fresh input because the original source is discarded.
