# 3. Setup

## Requirements
- Docker (with Compose)
- Python 3.12
- Node 22
- Git

## Option A: local development
```bash
# 1. Database: PostgreSQL 16 + pgvector on localhost:55432
docker compose up -d db

# 2. Backend
python -m venv .venv
.venv/Scripts/pip install -r backend/requirements.txt      # macOS/Linux: .venv/bin/pip
cd backend
../.venv/Scripts/alembic upgrade head                        # create the schema
../.venv/Scripts/python -m app.demo.seed_demo_db             # demo data (safe to re-run)
../.venv/Scripts/uvicorn app.main:app --port 8000            # API + in-process job worker

# 3. Frontend (new terminal)
cd frontend
npm install
npm run dev                                                  # http://localhost:5173
```
Open http://localhost:5173 and create an account. Then create a workspace and tick **Include demo data**.

Verification and invitation emails aren't actually sent in development. Read them under **Settings → Dev mailbox** or in the API log.

## Option B: everything in Docker
```bash
cp .env.example .env        # optional: add settings
docker compose --profile full up -d --build
# open http://localhost:8080
```
The API container applies migrations and seeds the demo data on first start. The worker runs as its own container.

## Add your AI key
Without a key, search and dashboards still work, but there are no AI answers. Open **Settings → AI keys** and add a Claude, OpenAI, Gemini, OpenRouter or Ollama key. Details are in [04-configuration.md](04-configuration.md).

## Check that it works
1. Sign in, open the demo workspace, and ask: *"Why did Electronics revenue fall in Q3 2026?"*
2. Run the tests:
```bash
cd backend && ../.venv/Scripts/python -m pytest tests -q     # needs the db container
cd frontend && npm run typecheck && npm run build
```
Tests use a deterministic fake model, so they need no key and no network.

## Production
1. Set `NEXUS_ENV=production`, a strong `NEXUS_SECRET_KEY` (32+ chars), and `NEXUS_COOKIE_SECURE=true`. Serve over HTTPS. The API refuses to start in production without these.
2. Set `NEXUS_RUN_WORKER_IN_PROCESS=false` and run one or more `python -m app.worker` processes. Workers scale horizontally.
3. Set `NEXUS_PUBLIC_APP_URL` and `NEXUS_CORS_ORIGINS` to your real address.
4. Configure real email: `NEXUS_MAILER=smtp` plus the SMTP settings.
5. Back up PostgreSQL (including the audit log) and the document storage volume (`NEXUS_STORAGE_DIR`).
6. Keep `NEXUS_SECRET_KEY` stable. Changing it makes saved database passwords unreadable, and each connection must then be re-entered.
7. Connect customer databases with a dedicated read-only login.

## Troubleshooting
| Problem | Fix |
|---|---|
| "Authentication failed: check the username and password" | The database rejected the login. Re-type the password (browsers may autofill the wrong one), check the user's allowed host, and for Atlas use auth database `admin`. |
| Can't connect to a cloud database | Allow your server's IP in the provider's network settings (for example Atlas Network Access). |
| "No AI model is set up for you yet" | Add your key under Settings → AI keys. |
| Answer says the workspace has no data | Connect a source or upload documents, or create a workspace with demo data. |
| Free plan limit (1 connection) | Upgrade the plan under Billing. |
| Database won't start | Check Docker is running and port 55432 is free. |
| Emails don't arrive | In development they are only shown in Settings → Dev mailbox. |
| Stored passwords stopped working | `NEXUS_SECRET_KEY` changed. Re-enter the connection passwords. |
