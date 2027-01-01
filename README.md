# DevPulse — Unified Developer Workspace with Project Intelligence

DevPulse is a full-stack unified engineering workspace and GitHub-based project intelligence layer, built as an engineering portfolio project. It combines a Django and Django REST Framework backend, PostgreSQL, Django Channels WebSockets, Dockerized Meilisearch, and a React and TypeScript frontend.

## Implemented Architecture & Features

### Unified Team Workspace

The `workspaces` app provides projects and Kanban tasks with project-scoped `TASK-<n>` identifiers, Markdown project docs, Cloudinary-backed project file storage, and an API Workspace with collections and saved requests. The `search` app provides `Ctrl+K` / `Cmd+K` full-text search backed by Meilisearch, with a PostgreSQL fallback. The `notifications` app delivers real-time updates through Django Channels and WebSockets.

### GitHub Integration & Project Intelligence

The `github_sync` app connects a repository and syncs commits, pull requests, and CI workflow runs through the GitHub API. References to `TASK-<n>` in commit and PR text create informational links only; they never automatically change task status.

The Insights view displays a weighted 0–100 Engineering Health Score and rule-based delivery bottleneck alerts for PR review delay, CI failures, inactivity in synced GitHub observations, and task deadlines. Freshness and insufficient-data indicators qualify the results.

### Security Architecture

- **Authentication and authorization:** JWT authentication with rotating refresh tokens and blacklisting, plus workspace roles `OWNER`, `ADMIN`, `MEMBER`, and `VIEWER`.
- **API Workspace execution:** The backend accepts HTTP and HTTPS destinations on ports 80 and 443, rejects credentials in URLs, and blocks private, loopback, link-local, reserved, cloud metadata, and IPv6 transition destinations. It validates all DNS answers and connects to a validated address while retaining the hostname for TLS. Redirect following and environment proxy settings are disabled. Requests also have time, header, and body limits.
- **File uploads:** The backend validates file names, allowed extensions, size, declared MIME type, and content signatures or text encoding before storing files through Cloudinary.

### Health score notes

The score uses available task velocity, PR health, and CI stability signals, renormalizing their original weights when data is missing. Deploy frequency and documentation coverage are currently unavailable signals; they are not inferred from CI or document counts. A score may be shown without a rating when the available weight is below 50. GitHub observations are subject to sync freshness and snapshot limits, and task velocity reflects the current persisted completion state rather than an event history.

## Technology

| Layer | Tools |
| --- | --- |
| Frontend | React, TypeScript, Vite, Tailwind CSS, Axios |
| Backend | Django, Django REST Framework, Simple JWT, Django Channels |
| Data and search | PostgreSQL, Meilisearch, Celery |
| Integrations | GitHub REST API, Cloudinary |

### Selected API Routes

All routes are under `/api/`; project identifiers are UUIDs.

| Route | Purpose |
| --- | --- |
| `auth/register/`, `auth/login/`, `auth/refresh/`, `auth/logout/` | Account and token operations |
| `workspaces/` and `workspaces/<workspace_id>/projects/` | Workspace and project operations |
| `projects/<project_id>/tasks/` and `projects/<project_id>/documents/` | Project tasks and docs |
| `projects/<project_id>/api/collections/` and `requests/<id>/run/` | API collections and saved request execution |
| `projects/<project_id>/github/` and `projects/<project_id>/github/sync/` | Repository connection and sync |
| `projects/<project_id>/health/`, `projects/<project_id>/health/recompute/`, `projects/<project_id>/alerts/` | Health and engineering alerts |
| `search/` and `notifications/` | Search and notification APIs |

## Repository Structure

```text
projectos/       Django settings, routing, ASGI and Celery configuration
workspaces/      Workspaces, projects, tasks, docs, API workspace and files
github_sync/     GitHub sync, task references, health scoring and alerts
notifications/   Notification API and WebSocket consumers
search/          Search API, indexing and PostgreSQL fallback
users/           User accounts and authentication
frontend/        React and TypeScript application
.env.example     Example backend configuration
```

## Local Development Setup

The commands below use PowerShell on Windows. Prerequisites are Python, Node.js and npm, PostgreSQL, and Docker. Run backend commands from the repository root. Cloudinary credentials are needed for file storage, and a GitHub token is needed to connect a repository.

1. **Create a Python environment and install backend dependencies.**

   ```powershell
   python -m venv venv
   .\venv\Scripts\python.exe -m pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

   Edit `.env` locally. Set a development `SECRET_KEY` and PostgreSQL credentials. The example uses database `projectos_db`, user `postgres`, and port `5432`; create that database in your PostgreSQL installation or adjust `DB_NAME` and the other `DB_*` values to match. For example, if PostgreSQL's command-line tools are on your path:

   ```powershell
   createdb -U postgres projectos_db
   ```

2. **Start Meilisearch in Docker.** Choose a local master key of at least 16 characters and keep it private. The named volume retains the index, and the port is bound to localhost.

   ```powershell
   $MeiliMasterKey = 'replace-with-a-local-key-at-least-16-characters'
   docker volume create devpulse_meili_data
   docker run -d --name devpulse-meilisearch -p 127.0.0.1:7700:7700 -v devpulse_meili_data:/meili_data -e "MEILI_MASTER_KEY=$MeiliMasterKey" getmeili/meilisearch:v1.11
   ```

   In `.env`, set `MEILI_ENABLED=True`, set `MEILI_MASTER_KEY` to the same master key, and keep `MEILI_URL=http://127.0.0.1:7700`. The application also requires a **distinct search-only key** in `MEILI_SEARCH_KEY`; this setting must be added because it is not in `.env.example`. Obtain the default search key from the local Meilisearch keys endpoint, or create a search-only key, and put that key in `.env`. For example, the following displays the default search key locally; do not share the output:

   ```powershell
   $keys = Invoke-RestMethod -Uri http://127.0.0.1:7700/keys -Headers @{ Authorization = "Bearer $MeiliMasterKey" }
   ($keys.results | Where-Object { $_.name -eq 'Default Search API Key' }).key
   ```

   Keep `CELERY_TASK_ALWAYS_EAGER=True` from the example for local indexing without a worker.

3. **Configure optional integrations in `.env`.**

   - For GitHub connections, generate a Fernet key with `.\venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` and set it as `GITHUB_TOKEN_ENCRYPTION_KEY`. Use a GitHub token with access to the repository and the resources to be synced.
   - For file uploads and protected delivery, configure the `CLOUDINARY_*` values in `.env.example`, including a Cloudinary authentication token key.
   - `REDIS_URL` may remain empty for local development; Channels then uses an in-memory layer. The example enables eager Celery execution, so a local worker is not required for that setup.

4. **Migrate and start Django.**

   ```powershell
   .\venv\Scripts\python.exe manage.py migrate
   .\venv\Scripts\python.exe manage.py reindex_search
   .\venv\Scripts\python.exe manage.py runserver
   ```

   The reindex command configures the search index and queues existing resources. The API and WebSocket application run at `http://127.0.0.1:8000` with the default settings.

5. **Start the frontend in a second terminal.**

   ```powershell
   cd frontend
   npm install
   npm run dev -- --port 3000 --strictPort
   ```

   Open the local URL printed by Vite. Port 3000 is included in the example backend CORS origins. The frontend defaults to the backend at `http://127.0.0.1:8000`; set `VITE_API_URL` in the frontend environment if your backend runs elsewhere. Register an account, create a workspace and project, then use the Insights tab to connect and sync a repository.

## Checks

From the repository root:

```powershell
.\venv\Scripts\python.exe -m test_infrastructure.run --backup 'C:\path\to\projectos-backup.dump' --pg-restore docker
```

The isolated runner verifies the completed development backup before starting
disposable PostgreSQL and Meilisearch containers. See
[isolated backend tests](test_infrastructure/README.md) for requirements,
guard checks and interruption recovery.

From `frontend/`:

```powershell
npm run lint
npx tsc -b
npm run build
```

## In Progress / Roadmap

- **Phase 4 Step 5 (In Development):** Historical health trend tracking and deterministic, guided next-step recommendations.
- **Upcoming:** Workspace audit logs and production cloud deployment (Dockerized backend, managed PostgreSQL, and Redis) — **live hosted demo coming soon**.

## License

This project is licensed under the MIT License — see the `LICENSE` file for details.
