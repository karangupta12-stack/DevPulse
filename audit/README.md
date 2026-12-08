# Audit logs

`record_audit` is an internal API: callers supply authenticated server-side users
and identifiers from authorized objects. `POLICY` selects scope, object type and
the exact detail keys. Labels are fixed object types or `TASK-n`; names, emails,
credentials and arbitrary request data are not persisted.

Required inserts share their local business transaction. An audit-storage outage
therefore blocks login and the audited actions: an intentional integrity-over-
availability choice. Failed-login recording is the exception: it is anonymous,
best effort, and admitted by a fixed calendar-minute cache budget (default 120;
`AUDIT_FAILED_LOGIN_LIMIT`). Cache failure suppresses recording. The default local
memory cache is process-local, not a distributed production limit. Configure a
shared cache with atomic add/increment in Phase 5. No existing login throttle was
configured; this change does not introduce or remove a credential throttle.

Rejected credentials retain the existing HTTP 400 and error body. The login view
catches `CredentialRejection` and returns directly, so DRF's exception handler
does not mark an `ATOMIC_REQUESTS` transaction for rollback. The anonymous insert
has its own savepoint to recover safely from storage failure. Production settings
currently do not enable `ATOMIC_REQUESTS`.

Read APIs:

- `/api/workspaces/<uuid>/audit-logs/`: current OWNER/ADMIN membership required;
  MEMBER/VIEWER receive 403, nonmembers 404. Names use one current-members-only
  projection query and are nullable, with no email fallback.
- `/api/users/me/audit-logs/`: only the authenticated actor's AUTH history;
  anonymous failures are never included.

Both accept `actor_id`, `action`, `object_type`, `date_from`, `date_to`, `page_size`
and `cursor`, rejecting duplicates and unknown parameters. Dates are UTC
`YYYY-MM-DD`, inclusive on both ends, at most 180 calendar days; the default is
today and the preceding 179 days. Pages default to 50 and cap at 100. The signed,
opaque cursor expires after 24 hours and contains only `(occurred_at, id)`;
authorization and filters are reapplied on every request. Ordering and seeking
use both fields descending. Clients must retain their filters when following a
cursor. Read throttling is 120 requests/minute per authenticated user.

Manual GitHub sync records lease acceptance, not completion. Its event survives
subsequent failed or partial resource synchronization. No new transaction spans
GitHub network requests. Manual health recompute records only successful snapshot
and alert reconciliation. Its existing retry/cooldown gate is a separate committed
transaction and can remain after a failed recompute. Automatic recomputes do not
emit manual audit events.

Database transactions cannot undo Cloudinary operations. Upload persistence or
audit failure invokes the existing remote cleanup; cleanup can itself fail.
Deletion inserts the audit row before the remote operation, but a later database
commit failure can still leave the remote asset deleted and local metadata intact.
There is no invitation email operation in the current invitation creation path.

Instance `save()` updates and `delete()` raise, and admin is read-only for trusted
operational superusers. Queryset `update()`/`delete()` and raw SQL bypass the model
guard: this is bug-catching only, not tamper-proofing. Runtime/maintenance database
role separation is deferred to Phase 5.

The only intended application maintenance deletion path is:

```text
python manage.py prune_audit_logs --days 180 --dry-run
python manage.py prune_audit_logs --days 180
```

Retention accepts 1–36500 days, uses a UTC cutoff, and deletes strictly older rows
in batches of 1000. There is no scheduler or automatic cleanup. No audit events
are indexed in search, exported, or sent as notifications.
