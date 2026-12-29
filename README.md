# NexusAI

NexusAI is a multi-tenant business-intelligence assistant. It connects to PostgreSQL, MySQL/MariaDB, SQL Server and MongoDB databases and to business documents, answers questions with an auditable multi-step agent, and shows the SQL, sources and assumptions behind every number. You can turn answers into dashboards, reports and scheduled automations. Admin controls cover roles, approvals, quotas, a tamper-evident audit log and an **admin console** where administrators switch features on and off for the platform or a workspace. A **Monitoring** page shows quality, latency, cost, failures and system health, with run traces, request-id lookup, health checks and a debug bundle you can copy into a ticket. The app opens in dark mode by default.

It is a modular monolith: a FastAPI backend with an in-process or separate job worker, a React single-page app, and PostgreSQL with pgvector for everything stored, including vectors.

## How the chat works

- **Understanding the question:** before querying, the planner reads the permitted tables, metrics and document titles and returns a brief ([backend/app/ai/brief.py](backend/app/ai/brief.py)). If time matters and no period was given, the answer covers 1 January to today and says so. **Adjust** under the brief changes the period, split or filters.
- **Missing data:** the planner lists what no source holds. If the main fact is missing, the server runs no query and names the gap (plus related questions, if suggested questions are switched on). If only part is missing, that part is stated and the rest is answered.
- **Questions that build on each other:** a task that needs another task's answer waits for it and gets the real result. Independent tasks still run at the same time. If the needed answer is missing, the dependent task is skipped and says why.
- **Checked queries:** every query is checked for common mistakes before it runs, such as counting cancelled orders or counting rows twice ([backend/app/ai/query_check.py](backend/app/ai/query_check.py)).
- **Generated UI:** charts, diagrams, tables, timelines, checklists and input forms are drawn under the answer. The model returns data for known blocks ([backend/app/ai/genui.py](backend/app/ai/genui.py)), the server validates it, and [GenUI.tsx](frontend/src/components/GenUI.tsx) renders it. Charts of database results use the executed rows; figures the AI estimated are labelled. A chart drawn from a query can be saved to a dashboard, where it can be refreshed.
- **Developer panel:** owners and admins see the prompts, SQL, results and log lines behind each of their answers (**Developer** in the top bar).

## Quick start (local development)

Requirements: [uv](https://docs.astral.sh/uv/) and Node 22. Docker is optional.

On Windows, one step each:

```bat
setup.bat          :: packages, database, schema, demo data
start.bat          :: API on :8000, web app on :5173
setup.bat docker   :: or run the whole stack in Docker
```

No database setup is needed. In development, if the configured database (`NEXUS_DATABASE_URL`) can't be reached at startup, the API runs a private PostgreSQL + pgvector with its data in `backend/storage/localdb`, creates the schema and adds the demo data. It listens only on 127.0.0.1:55433 with **no password**, so any program on your machine can connect. Data saved there is not copied to your configured database. Turn it off with `NEXUS_AUTO_LOCAL_DB=false`.

Manual steps:

```bash
# 1. Database: PostgreSQL 16 + pgvector on localhost:55432 (app DB, demo DB, test DB)
docker compose up -d db

# 2. Backend
cd backend
uv sync                                        # creates backend/.venv from uv.lock
uv run alembic upgrade head                    # create the schema
uv run python -m app.demo.seed_demo_db         # synthetic e-commerce data (re-runnable)
uv run uvicorn app.main:app --port 8000        # API + in-process job worker

# 3. Frontend (new terminal)
cd frontend
npm install
npm run dev                                                 # http://localhost:5173 (proxies /v1 to :8000)
```

Open http://localhost:5173 (the landing page), choose **Get started free**, create an account, and let the setup wizard create a workspace with **Include demo data** checked. Emails such as verification links and invitations aren't sent in development. Read them under **Settings → Dev mailbox**, or in the API log.

### Enabling AI

NexusAI ships with no default model provider. Each user adds their own key in **Settings → AI keys** (also offered during setup): Claude (Anthropic), OpenAI, Google Gemini, Groq, OpenRouter, or a self-hosted Ollama server. A key belongs to that user only. It is encrypted at rest, never returned to the browser, and used only for that user's own chat, reports, dashboards and evaluations, in any workspace they belong to. "Check key & load models" validates the key against the provider and lists its models.

Without a key, everything except AI generation still works: document search returns the matching passages without synthesis, and the query runner, dashboards from SQL, documents and admin features all run.

Optionally, the server operator can configure a shared fallback model in `.env` (see [.env.example](.env.example)) for users who haven't added a key:

```bash
NEXUS_ANTHROPIC_API_KEY=...      # smart: claude-opus-5-5, fast: claude-haiku-5-5
# or NEXUS_OPENAI_API_KEY=..., or NEXUS_COMPAT_BASE_URL=http://localhost:11434/v1 + NEXUS_COMPAT_MODELS=[...]
```

`NEXUS_AI_ALLOW_CUSTOM_BASE_URLS` (default `true`) lets users point Ollama at any http(s) address the API server can reach. Turn it off on shared deployments where that server can reach internal services.

Web research also needs `NEXUS_SEARCH_PROVIDER` (tavily, brave or searxng) and its key, plus the **Settings → AI & research** toggle in each workspace.

### Feature switches
Every major feature (chat, documents, web research, dashboards, reports, exports, automations, approvals, evaluations, each database engine, demo data, audit viewer, invitations, billing, developer panel, personal AI keys) can be switched off. Platform defaults are in [backend/config/features.json](backend/config/features.json) (override the path with `NEXUS_FEATURES_FILE`). Platform admins and workspace owners/admins change them in the **Admin console** (`/app/admin-console`). A feature is active only when both the platform and the workspace allow it. To make yourself a platform admin:

```sql
UPDATE users SET is_platform_admin = true WHERE email = 'you@example.com';
```

Details and a description of every key: [docs/guide/08-admin-console-and-feature-switches.md](docs/guide/08-admin-console-and-feature-switches.md).

### Monitoring and troubleshooting
Owners and admins open **Monitoring** (tabs: Overview, Runs & traces, Jobs, Health, Request lookup, Audit summary, Evaluations; platform admins also get Logs and Platform). When something fails, the error shows a **Reference** id. Paste it into **Request lookup** to find the run, job and audit events it caused, open the run's trace, and copy a sanitised debug bundle. The **Audit** page has filters, change diffs, an activity summary, verification and CSV/JSON export. An optional Prometheus endpoint (`GET /metrics`) is off until you set `NEXUS_METRICS_ENABLED=true` and `NEXUS_METRICS_TOKEN`. The Logs tab shows the API process's recent log lines only (`NEXUS_LOG_BUFFER_SIZE`). A separately run worker logs to its own output. Details: [docs/guide/10-monitoring-and-troubleshooting.md](docs/guide/10-monitoring-and-troubleshooting.md).

### Full stack in Docker

```bash
cp .env.example .env    # optional: add provider keys
docker compose --profile full up -d --build
# http://localhost:8080  (nginx serves the SPA and proxies /v1 to the API)
```

The API container applies migrations and seeds the demo database on first start. The worker runs as a separate container. The API image includes `config/features.json` (all features on). To use your own file, mount it and set `NEXUS_FEATURES_FILE`.

## Demo data

The demo workspace connects to `nexus_demo`, a deterministic, entirely fictional dataset for a company called "Kestrel Commerce". It runs from 2025-01 to 2026-11 and has 2,400 customers, 47 products, about 27.5k orders, returns, inventory and campaigns. The workspace also indexes seven fictional policy and report documents. The data contains planted patterns you can investigate:

- Electronics revenue fell in Q3 2026 (a Voltline supplier stock-out). The supplier agreement and business review explain it.
- Echo headphones have an unusually high return rate (see the refund policy).
- The Monsoon Mega Sale under-performed its budget.

Try: *"Why did Electronics revenue fall in Q3 2026?"*

The demo connection uses a dedicated `nexus_readonly` role with SELECT-only grants and read-only transactions by default.

## Testing

```bash
cd backend && uv run pytest -q                              # 367 passed, 3 skipped; needs the db container
cd frontend && npm run typecheck && npm run build
```

Tests run against the `nexus_test` database with a deterministic fake model. No provider key is needed and no network calls are made. They cover auth, tenancy isolation, SQL safety, multi-database connectors, personal AI keys, ingestion, chat orchestration (including query checks, missing data, dependent tasks, generated visuals and web research), the developer panel, approvals, automations, dashboards, reports, billing, audit immutability, feature switches and the monitoring and audit endpoints. The 3 skipped tests are live MySQL, SQL Server and MongoDB checks that need `NEXUS_LIVE_MYSQL`, `NEXUS_LIVE_MSSQL` and `NEXUS_LIVE_MONGO`.

Model-quality evaluations, such as NL→SQL accuracy against gold queries, retrieval recall, cited answers and agent routing, run from **Monitoring → Evaluations** once a model is configured. See [backend/app/evals](backend/app/evals).

## Updating backend packages

Add or remove packages with `uv add` / `uv remove` in `backend/`. To upgrade everything:

```bash
cd backend
uv lock --upgrade && uv sync
uv export --locked --no-hashes --no-dev --no-emit-project -o requirements.txt   # for pip users
```

## Deployment notes

To put NexusAI on a public Linux server with HTTPS, run `sudo ./deploy/install.sh your-domain.com` on it. See [Going live](docs/guide/11-going-live.md). For your own setup:

- Set `NEXUS_ENV=production`, a strong `NEXUS_SECRET_KEY`, and `NEXUS_COOKIE_SECURE=true`. Serve over HTTPS. The API refuses to start in production without these.
- Run migrations (`alembic upgrade head`, six so far) on every upgrade.
- Run the API with `NEXUS_RUN_WORKER_IN_PROCESS=false` and one or more `python -m app.worker` processes. The queue uses `SKIP LOCKED`, so workers scale horizontally.
- Back up PostgreSQL, including the audit log, and the document storage volume (`NEXUS_STORAGE_DIR`).
- Supported sources: PostgreSQL, MySQL/MariaDB, Microsoft SQL Server and MongoDB. When connecting, the client picks which schemas (or, for MySQL and MongoDB, databases) are included. Only those are discovered, shown to the model, and queryable. The choice can be changed later under Source → Access.
- Connect customer databases with a dedicated read-only role. NexusAI enforces read-only access itself (SQL validation, then a READ ONLY transaction with a statement timeout), but defense in depth matters.
- Keep `NEXUS_SECRET_KEY` stable. Rotating it makes the stored data-source passwords undecryptable, and each connection must then be re-entered.

## Documentation

- [docs/guide/](docs/guide/README.md): full guide: what NexusAI does, setup, configuration (every setting), user guide, security and limits, API reference, admin console and feature switches
- [docs/guide/09-connecting-databases.md](docs/guide/09-connecting-databases.md): connect local and online PostgreSQL, MySQL, SQL Server and MongoDB, with a connection string cheat sheet
- [docs/guide/10-monitoring-and-troubleshooting.md](docs/guide/10-monitoring-and-troubleshooting.md): metrics, run traces, health checks, audit, debugging failures, Prometheus and log caveats
- [docs/guide/11-going-live.md](docs/guide/11-going-live.md): put it on a public server with HTTPS, update it, back it up
- [docs/architecture.md](docs/architecture.md): architecture, components, data model, request flows, security model
- [docs/roadmap.md](docs/roadmap.md): phased plan, acceptance status, known limitations and deferred work
- [docs/decisions/](docs/decisions/): architecture decision records

## Repository layout

```
backend/   FastAPI app (app/), Alembic migrations, config/features.json, tests
  app/features.py   feature-switch registry and rules (config/features.json holds platform defaults)
  app/api/          routers, auth & tenancy dependencies, error contract
  app/ai/           model gateway, orchestrator, SQL agent, query checks, retrieval, analytics, research, charts, generated UI, developer trace, prompts
  app/connectors/   PostgreSQL, MySQL/MariaDB, SQL Server and MongoDB connectors; SQL and Mongo safety policies
  app/ingestion/    parsers and chunker
  app/services/     jobs, documents, chat, reports, dashboards, automations, approvals, audit, plans, mail, metrics, health
  app/evals/        versioned evaluation datasets and runner
  app/demo/         synthetic demo database seed and documents
frontend/  React 19 + Vite + Tailwind single-page app: landing page, setup wizard, app, admin console (src/pages, src/components, src/lib)
infra/     database init script
docs/      requirements (docx), architecture, roadmap, ADRs
```
