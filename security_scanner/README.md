# Project security scans

This synchronous API reports **potential issues** in one source file. A reviewer
must establish whether a finding is exploitable. An empty report does not prove
safety. The scanner never runs the submitted program, imports its modules or
automatically sends it to an external model.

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
The language defaults to Python. Supported language identifiers are `python`,
`javascript`, `jsx`, `typescript`, `tsx` and `java`. Alternatively send
`multipart/form-data` with exactly one `file` part using the matching lowercase
extension `.py`, `.js`, `.jsx`, `.ts`, `.tsx` or `.java`. Upload language is inferred
from the extension. An optional `X-Scan-Language` header must match it. The byte
limit is 204,800 after JSON decoding. Uploads must be UTF-8. Empty files,
comments alone, binary control characters and invalid syntax are rejected.
POST accepts no metadata such as project or user IDs from the body.

Lists use one-based `page` and `page_size` (default 20, capped at 50), newest
first with UUID as a tie breaker. Lists omit findings. Reports include one-based
line numbers, rule IDs, severity, confidence, CWE, OWASP Top 10 (2021),
plain-text redacted snippets, explanations and suggested fixes. Severity estimates
impact and confidence estimates the pattern match. Both are qualitative.
Display JSON finding strings as text. The separate report endpoints are
described below.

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

## Reports and remediation

Append these paths to the item URL. All four existing roles can download
reports. Owner, admin and member can create tasks and rescan. Each endpoint
uses the existing read or write throttle for its method.

| Method | Suffix | Result |
| --- | --- | --- |
| GET | `export/markdown/` | Markdown attachment |
| GET | `export/pdf/` | Text-only PDF attachment |
| POST | `findings/{finding_id}/task/` | 201 with Kanban task id, number and status |
| POST | `rescan/` | 201 with a new scan, previous_scan_id and comparison |
| POST | `findings/{finding_id}/confirm/{previous_finding_id}/` | 200 with linked task summary |

Downloads use UUID filenames, a 256 KiB ceiling and a maximum of 100 findings.
Only catalog text and recognized snippet variants are rendered. The PDF writer
uses a built-in font and ASCII text with no external resources. Counts cover
retained findings. Truncated reports carry a warning.

Task creation accepts an empty body or a JSON object up to 1 KiB with optional
`assignee` UUID. The server supplies the title, description and priority. Task
assignment follows the workspace rules and notification flow. A second request
for a linked finding returns 409. Scan details expose each finding's live
`task` summary or null. Explicit task deletion allows a replacement. Deleting
a scan removes unused links and preserves the Kanban tasks. Rescanning never
changes task status.

Submit a fresh JSON or multipart body using the original scan input contract.
The new scan counts against the project quota. Both the original scan and the
new report are retained until explicitly deleted. The comparison snapshot
survives deletion of its baseline. Historical IDs may then refer to deleted rows.

The fingerprint is SHA-256 over the public ruleset version, rule ID and canonical
redacted operation. It excludes source values, names, line numbers and file
paths. A unique match in both scans is an unconfirmed candidate.
It cannot prove the same code location or underlying defect. A different
operation can appear as a disappearance and a new pattern. Use the same file
and review matches before acting.

- `complete` reports unconfirmed previous/current finding UUID pairs in `candidates`,
  current UUIDs in `new` and previous UUIDs in `no_longer_detected`.
  The legacy `persistent` array is empty. No task is inherited automatically.
- `partial` also lists `ambiguous` groups with previous/current UUID arrays.
  Duplicate patterns and rules coalesced on one line are excluded from definite
  classifications. Absence of a pattern is never evidence of verified repair.
- `incomplete` (truncation, missing rows or unrecognized metadata) and
  `incompatible` (language or ruleset mismatch) contain only a status.
  Pre-upgrade scans lack duplicate information and are treated as legacy.
  They can still be exported, linked to tasks and rescanned. The next scan
  provides a versioned baseline.

An authorized member can explicitly confirm a candidate against a previous finding
that has a task. Confirmation is idempotent and rejects incompatible scans,
cross-project references and existing task conflicts. It records a sanitized
audit event and leaves the Kanban status unchanged.

The PostgreSQL project guards reject mismatched links and moving linked tasks
between projects. Task creation audits the finding UUID and task number.
Rescans audit scan creation and the baseline UUID in one transaction.

## Optional AI guidance

After applying the llm migrations in the intended environment, configure the
provider on all application processes and run `python manage.py activate_llm`
with those same settings. Run the command for every provider, model or key
change, including disabling AI. Activation fails while any AI request is
active. Drain requests and retry. Processes with mismatched configuration fail
closed. A keyed credential digest, never the API key, is stored with the shared
generation. Keep Django's SECRET_KEY consistent across processes. A change to
SECRET_KEY requires another activation. Restore operations must preserve the
generation database and signing key together or rotate the signing key.

Scanning and reporting work without AI. Keep `LLM_PROVIDER=none` (default) to
disable it. For `groq`, configure `GROQ_API_KEY` and `GROQ_MODEL`. For `gemini`,
configure `GEMINI_API_KEY` and `GEMINI_MODEL`. Use a plain JSON-capable chat
model with no built-in tools, a bare Gemini model ID or a Groq model ID.
Use a consistent configuration across processes. Apply the llm and audit
migrations before enabling. Review the provider's retention and billing
terms and set account limits. Calls can incur charges.

Owner, admin and member can POST JSON to these paths relative to a scan.
Each body is limited to 1 KiB and counts against scanner write throttling.

1. `findings/{finding_id}/ai/preview/` accepts `{}` or, for example,
   `{"context":{"framework":"django","surface":"web"}}`. The only additional
   context allowed is framework (django, drf, flask, fastapi, stdlib for Python,
   node, express, react for JavaScript-family scans, or spring, spring-boot,
   spring-security, jdbc, servlet, jdk for Java) and
   surface (web, cli, background). Both are optional. No external call occurs.
2. Display the returned provider, model, instructions and data verbatim as
   text for review. Data comes from the rule catalog and approved choices.
   After explicit approval, POST to `findings/{finding_id}/ai/` with
   `{"provider":"groq","consent":true,"preview_token":"...","context":{"framework":"django","surface":"web"}}`
   using the exact preview provider, token and context. The signed preview is
   scoped to the user, project, scan, finding, content, provider and model.
   It expires in five minutes and is consumed on admission, even on failure.
3. A 200 response includes provider, advisory=true and a suggestion with
   explanation, impact, remediation, fix and example (possibly empty).
   Treat every field as untrusted plain text. Never render as markup, execute,
   or automatically apply it. Suggestions may be incorrect or unsafe.
   Review changes and rescan independently.

Invalid consent or input returns 400, throttling, replay or quota exhaustion
429, malformed answers 502, disabled or unavailable service 503 and timeouts
504. There is no automatic retry or provider fallback. The transport uses
a 4 KiB payload cap, 1024 generated tokens, 32 KiB response cap and 15-second
async timeout. PostgreSQL admits two simultaneous calls globally and one
per user, ten per rolling minute globally and 200 per rolling day globally
(20 per user). The audit records dispatch intent, provider and finding ID.
No answers, prompts or credentials are stored. Keep HTTP wire tracing and
request body logging disabled.

Completed usage rows are pruned on admission after 24 hours. Active rows
fail closed after a process crash. Drain all callers, independently verify
the abandoned request has stopped, then have an operator mark only its
exact usage token inactive. Never clear permits solely on elapsed time.

## JavaScript and TypeScript detection

JavaScript, JSX, TypeScript and TSX use the JS-prefixed catalog. The
syntax-only rules report
potential SQL construction, disabled authentication, literal credentials,
weak hashes, disabled CSRF controls, unverified JWTs, insecure settings,
dynamic execution, shell commands, unsafe deserialization, HTML injection,
dynamic outbound URLs and dynamic file paths. Patterns recognize selected
Node, Express and React spellings. Matching is syntactic and does not prove
attacker control or exploitability. Aliases, custom wrappers, inter-file flows,
framework middleware ordering, dataflow, sanitization, many library APIs and
indirect settings are not resolved. React HTML injection is flagged even when
the input may have been sanitized. SQL and path checks do not prove taint.
No finding is evidence that code is vulnerable, and no findings do not establish
that code is safe.

## Java detection

Submit `{"language":"java","code":"class Sample { }"}` or upload one
`.java` file. The isolated worker uses the pinned Tree-sitter Java grammar.
It runs no JVM, compiler, annotation processor or build tools. The `java-v1`
ruleset uses fixed redacted snippets. A repeated rule on one line is
ambiguous. A unique match on rescan is a candidate requiring explicit
confirmation before an existing task can be linked.

| Rule | Selected syntax checked |
| --- | --- |
| JAVA-SQL | Concatenation or formatting inside JDBC, JdbcTemplate and native query calls |
| JAVA-AUTH | Spring Security anyRequest().permitAll() and @PermitAll |
| JAVA-SECRET | Nonempty string literals assigned to credential names, selected setters and JDBC passwords |
| JAVA-HASH | MD5 and SHA-1 MessageDigest calls |
| JAVA-CSRF | Spring Security disable chains, expression lambdas and method references |
| JAVA-JWT | JWT.decode, unsigned claims parsing and Algorithm.none |
| JAVA-CONFIG | Hostname verifier lambdas that return true unconditionally |
| JAVA-EXEC | Dynamic eval arguments |
| JAVA-CMD | Dynamic Runtime.exec, ProcessBuilder executables and selected shell arguments |
| JAVA-DESERIALIZE | ObjectInputStream construction, readObject and readUnshared |
| JAVA-XSS | Dynamic writes directly through a servlet response writer |
| JAVA-SSRF | Dynamic URL construction and selected Spring HTTP client calls |
| JAVA-PATH | Dynamic file constructors, Paths.get, Path.of and resolve |

These checks use local syntax and API names. They cannot resolve types,
follow values through variables or wrappers, verify compilation, or inspect
Spring Boot properties, YAML, templates and other files. Identically named
methods, public routes, encoded output and previously validated values can
trigger findings. Aliases, indirect SQL construction, assembled credentials,
escaped identifiers and custom security filters can evade detection.
