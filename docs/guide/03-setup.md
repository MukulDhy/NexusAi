# 3. Setup

## Requirements
- [uv](https://docs.astral.sh/uv/) (it provides Python 3.12)
- Docker (with Compose), optional
- Node 22
- Git

## Quick setup on Windows
```bat
setup.bat          :: packages, database, schema, demo data
start.bat          :: API on :8000, web app on :5173
setup.bat deps     :: packages only
setup.bat docker   :: whole stack in Docker on :8080
```
No database setup is needed. If `NEXUS_DATABASE_URL` (default: port 55432) can't be reached at startup, the API runs a private PostgreSQL + pgvector with its data in `backend/storage/localdb`, on 127.0.0.1:55433 with no password, and creates the schema and demo data. Development only; `NEXUS_AUTO_LOCAL_DB=false` turns it off. Stop it with `uv run python -m app.localdb stop` in `backend/`. With your own server, it needs the pgvector extension, and the demo data also needs the `NEXUS_DEMO_DATABASE_*` settings.

## Option A: local development
```bash
# 1. Database: PostgreSQL 16 + pgvector on localhost:55432
docker compose up -d db

# 2. Backend
cd backend
uv sync                                                      # creates backend/.venv
uv run alembic upgrade head                                  # create the schema
uv run python -m app.demo.seed_demo_db                       # demo data (safe to re-run)
uv run uvicorn app.main:app --port 8000                      # API + in-process job worker

# 3. Frontend (new terminal)
cd frontend
npm install
npm run dev                                                  # http://localhost:5173
```
Open http://localhost:5173. The landing page has **Get started free**. Create an account, and the setup wizard walks you through creating a workspace (tick **Include demo data**), adding your AI key, connecting data and uploading documents.

Verification and invitation emails aren't actually sent in development. Read them under **Settings → Dev mailbox** or in the API log.

## Option B: everything in Docker
```bash
cp .env.example .env        # optional: add settings
docker compose --profile full up -d --build
# open http://localhost:8080
```
The API container applies migrations and seeds the demo data on first start. The worker runs as its own container. The API image ships `config/features.json` (every feature on). To use your own file, mount it and set `NEXUS_FEATURES_FILE` ([chapter 8](08-admin-console-and-feature-switches.md)).

## Add your AI key
Without a key, search and dashboards still work, but there are no AI answers. Open **Settings → AI keys** and add a Claude, OpenAI, Gemini, Groq, OpenRouter or Ollama key. Details are in [04-configuration.md](04-configuration.md).

## Check that it works
1. Sign in, open the demo workspace, and ask: *"Why did Electronics revenue fall in Q3 2026?"*
2. Run the tests:
```bash
cd backend && uv run pytest -q                               # needs the db container; 367 passed, 3 skipped
cd frontend && npm run typecheck && npm run build
```
Tests use a deterministic fake model, so they need no key and no network. The 3 skipped tests are live-connector checks that run only when `NEXUS_LIVE_MYSQL`, `NEXUS_LIVE_MSSQL` and `NEXUS_LIVE_MONGO` point at a real server.

## Production
The quickest way is the install script: see [chapter 11, Going live](11-going-live.md). It takes care of steps 1, 2, 3, 9 and 10 and makes daily backups on the server. If you set things up yourself:

1. Set `NEXUS_ENV=production`, a strong `NEXUS_SECRET_KEY` (32+ chars), and `NEXUS_COOKIE_SECURE=true`. Serve over HTTPS. The API refuses to start in production without these.
2. Set `NEXUS_RUN_WORKER_IN_PROCESS=false` and run one or more `python -m app.worker` processes. Workers scale horizontally.
3. Set `NEXUS_PUBLIC_APP_URL` and `NEXUS_CORS_ORIGINS` to your real address.
4. Configure real email: `NEXUS_MAILER=smtp` plus the SMTP settings.
5. Back up PostgreSQL (including the audit log) and the document storage volume (`NEXUS_STORAGE_DIR`).
6. Keep `NEXUS_SECRET_KEY` stable. Changing it makes saved database passwords unreadable, and each connection must then be re-entered.
7. Connect customer databases with a dedicated read-only login.
8. Make at least one person a platform admin so they can use the platform feature switches: `UPDATE users SET is_platform_admin = true WHERE email = '...';` Decide which features to leave on ([chapter 8](08-admin-console-and-feature-switches.md)).
9. If you run behind a reverse proxy, make sure the API sees real client addresses (the per-IP login limit depends on it), and don't expose port 8000 directly.
10. Run migrations (`alembic upgrade head`) on every upgrade. There are six: initial schema, personal AI keys, evaluation runs per workspace, platform settings, observability (request ids, job history, connection health checks), and the developer trace saved with each answer. In Docker the API container does this on start.

## Troubleshooting
| Problem | Fix |
|---|---|
| "Authentication failed: check the username and password" | The database rejected the login. Re-type the password (browsers may autofill the wrong one), check the user's allowed host, and for Atlas use auth database `admin`. |
| Can't connect to a cloud database | Allow your server's IP in the provider's network settings (for example Atlas Network Access). |
| "No AI model is set up for you yet" | Add your key under Settings → AI keys. |
| Answer says the workspace has no data | Connect a source or upload documents, or create a workspace with demo data. |
| Free plan limit (10 connections) | Delete an unused source, or upgrade the plan under Billing. |
| Database won't start | Check Docker is running and port 55432 is free. |
| Emails don't arrive | In development they are only shown in Settings → Dev mailbox. |
| "... is turned off by the platform administrator" (403 `feature_disabled`) | A feature switch is off. A workspace admin can check the Admin console. A platform admin can change platform switches. |
| No Admin console in the sidebar | Only owners and admins see it. Platform features need `is_platform_admin`. |
| Too many requests while signing in | The per-IP limit (`NEXUS_AUTH_RATE_LIMIT_PER_MINUTE`) was hit. Wait a minute. |
| Something failed and you need to know why | Note the **Reference** in the error, then use Monitoring → Request lookup and Health. See [chapter 10](10-monitoring-and-troubleshooting.md) |
| Jobs stay queued | No worker is running. Start `python -m app.worker` (or set `NEXUS_RUN_WORKER_IN_PROCESS=true`). Monitoring → Health shows worker status |
| Stored passwords stopped working | `NEXUS_SECRET_KEY` changed. Re-enter the connection passwords. |
