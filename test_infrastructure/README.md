# Isolated backend tests

The launcher uses a dedicated Docker PostgreSQL 16 container and a separate
disposable Meilisearch container. It does not connect to the development
database or read database credentials from `.env`. Both services bind to
random loopback ports and use generated credentials and temporary filesystem
storage. A fresh database name and container names are created for each run.
The launcher uses cached images and does not pull images.

Before a run, obtain a completed custom-format PostgreSQL archive of
`projectos_db`. The launcher requires `pg_restore` to list the archive and
generate its entire restore script to the null device without a database
connection. It verifies the archive reports the expected database and table
data, and that the file does not change during verification. This checks
readability and completion signals. It does not establish backup freshness,
completeness of the selected data, or successful restoration. Verify backup
provenance and a restore independently.

On Windows PowerShell, from the repository root, use the approved command
below. Replace the path with the completed archive. Add `--pg-restore` with
the absolute executable path if `pg_restore` is not on `PATH`.
The Docker option below uses the cached PostgreSQL client image in temporary,
network-disabled, read-only utility containers and streams the archive through
standard input. It works when Windows blocks the installed executable.

```powershell
.\venv\Scripts\python.exe -m test_infrastructure.run --backup 'C:\path\to\projectos-backup.dump' --pg-restore docker
```

To run selected test labels, append them after the backup arguments. Django
test options and alternate settings modules are deliberately rejected. The
launcher invokes `test_infrastructure.settings`, which prevents `.env` from
being read by the project settings. The guarded test runner validates the
container, port, generated database and user, and PostgreSQL system identifier
before migrations or tests. It uses the container's precreated database and
never calls Django's test database creation or destruction methods.

The launcher records each run and full Docker container IDs in
`.test-runs/<run-id>.jsonl`. The record contains no database credentials.
After a completed run, cleanup inspects each exact recorded ID, name, image,
labels and storage configuration before removing the container. It never
issues a database drop command. The database disappears with the PostgreSQL
container's temporary storage.

On interruption, startup failure, identity mismatch or uncertain ownership,
the launcher leaves recorded containers in place and reports their identities.
An operator must independently inspect the record and Docker metadata before
deciding how to recover. If Docker did not return an ID, the run record contains
the generated name but automatic cleanup is unavailable. Do not delete other
containers, named volumes or databases. POSIX behavior and parent-crash cleanup
of the security scanner worker remain separate production release gates.

The offline guard tests use mocked Docker, backup and database results. They
do not start a database or contact a service.

```powershell
.\venv\Scripts\python.exe -m unittest test_infrastructure.test_guard -v
```
