# 4. Configuration

All settings are environment variables with the `NEXUS_` prefix, defined in `backend/app/config.py`. They are read from the process environment, then from `.env` in the repository root or in `backend/`. Copy [.env.example](../../.env.example) to `.env`. Every value has a development default. Startup fails with a clear message if a value is invalid.

List values (`NEXUS_CORS_ORIGINS`, `NEXUS_COMPAT_MODELS`) are JSON arrays, for example `NEXUS_CORS_ORIGINS=["https://nexus.example.com"]`.

Besides these, two switches are read outside the settings class:

| Variable | Purpose |
|---|---|
| `NEXUS_FEATURES_FILE` | Path to the platform feature-switch file. Default `backend/config/features.json`. See [chapter 8](08-admin-console-and-feature-switches.md) |
| `NEXUS_MIGRATE_ON_START` | Docker only. When `true`, the container entrypoint runs `alembic upgrade head` and seeds the demo database before starting. Compose sets it on the `api` service only |

## Core
| Variable | Default | Purpose |
|---|---|---|
| `NEXUS_ENV` | `development` | `development`, `test` or `production` |
| `NEXUS_DATABASE_URL` | `postgresql+psycopg://nexus:nexus_dev_password@localhost:55432/nexus` | App database |
| `NEXUS_AUTO_LOCAL_DB` | `true` | Development only: if the database can't be reached at startup, run a private local PostgreSQL instead |
| `NEXUS_LOCAL_DB_PORT` | `55433` | Port of that private database (127.0.0.1 only, no password) |
| `NEXUS_SECRET_KEY` | dev-only value | 32+ characters. Derives the key that encrypts data-source passwords and personal AI keys. **Required in production.** Keep it stable |
| `NEXUS_PUBLIC_APP_URL` | `http://localhost:5173` | Used in email links |
| `NEXUS_CORS_ORIGINS` | `["http://localhost:5173","http://127.0.0.1:5173"]` | Allowed browser origins |
| `NEXUS_COOKIE_SECURE` | `false` | Must be `true` in production (HTTPS) |
| `NEXUS_SESSION_COOKIE_NAME` | `nexus_session` | Session cookie name |
| `NEXUS_SESSION_TTL_HOURS` | `336` (14 days) | Session lifetime |
| `NEXUS_STORAGE_DIR` | `backend/storage` | Where uploaded documents are stored. Back it up |
| `NEXUS_MAX_UPLOAD_MB` | `25` | Upload size limit |
| `NEXUS_RUN_WORKER_IN_PROCESS` | `true` | Run the job worker inside the API process. Set `false` when running `python -m app.worker` separately |

In production the API refuses to start unless `NEXUS_SECRET_KEY` is changed from the default and `NEXUS_COOKIE_SECURE=true`. Generate a key with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.

## Rate limits
| Variable | Default | Purpose |
|---|---|---|
| `NEXUS_RATE_LIMIT_PER_MINUTE` | `120` | Requests per signed-in user per minute |
| `NEXUS_AUTH_RATE_LIMIT_PER_MINUTE` | `20` | Register, login, forgot-password and reset-password calls per client IP per minute |

Limits are kept in memory, per API process. The client IP is the address the server sees. Behind a reverse proxy the server only sees the proxy unless it is told to trust forwarded headers (the Docker image starts uvicorn with `--proxy-headers`). See [known limitations](06-security-and-limits.md#known-limitations).

## AI providers
**Per user (recommended):** each user adds a key in **Settings → AI keys**.

| Provider | Needs | Notes |
|---|---|---|
| Claude (Anthropic) | API key | Official SDK |
| OpenAI | API key | Uses `max_completion_tokens` on `api.openai.com` |
| Google Gemini | API key | Via Google's OpenAI-compatible endpoint |
| Groq | API key | Via its OpenAI-compatible endpoint. One question can use more tokens than a low plan allows per minute |
| OpenRouter | API key | Many models behind one key |
| Ollama | Server address (http/https) | Self-hosted, no key needed |

Keys are encrypted, never shown again, and used only for their owner. Only Anthropic models have built-in prices. Other providers are metered for tokens at $0 cost, so budgets don't limit them. The `personal_ai_keys` feature switch can hide this screen ([chapter 8](08-admin-console-and-feature-switches.md)).

**Server-wide fallback (optional)**, used for users who have no personal key:

| Variable | Default | Purpose |
|---|---|---|
| `NEXUS_ANTHROPIC_API_KEY` | empty | Enables Anthropic. Defaults become `claude-opus-5-5` (smart) and `claude-haiku-5-5` (fast) |
| `NEXUS_OPENAI_API_KEY` | empty | Enables OpenAI |
| `NEXUS_OPENAI_BASE_URL` | `https://api.openai.com/v1` | OpenAI endpoint |
| `NEXUS_COMPAT_BASE_URL` | empty | Any OpenAI-compatible server (Ollama, vLLM, LM Studio, Groq, Together) |
| `NEXUS_COMPAT_API_KEY` | empty | Key for that server, if it needs one |
| `NEXUS_COMPAT_MODELS` | `[]` | JSON list of model names offered by that server |
| `NEXUS_MODEL_SMART` | empty | Default model for hard steps, as `provider:model` (provider is `anthropic`, `openai` or `compat`) |
| `NEXUS_MODEL_FAST` | empty | Default model for planning and grading, same format |
| `NEXUS_LLM_TIMEOUT_S` | `60` | Timeout for a model request, in seconds |
| `NEXUS_AI_ALLOW_CUSTOM_BASE_URLS` | `true` | Lets users point Ollama at any http(s) address the server can reach. Turn **off** on shared deployments where the server can reach internal services. Link-local addresses (such as `169.254.169.254`) are always rejected |

Workspace owners and admins can override the fallback models and set a monthly AI budget in **Settings → AI & research**. These apply only to members without a personal key.

**Embeddings:** `NEXUS_EMBEDDING_MODEL` (default `hash`). Values: `hash` (offline, weaker recall), `openai:text-embedding-3-small` or `compat:<model>`. Changing it requires re-indexing documents. Embeddings use this server setting, not personal keys.

## Web research (optional)
| Variable | Default | Purpose |
|---|---|---|
| `NEXUS_SEARCH_PROVIDER` | empty | `tavily`, `brave` or `searxng` |
| `NEXUS_TAVILY_API_KEY` | empty | Tavily key |
| `NEXUS_BRAVE_API_KEY` | empty | Brave key |
| `NEXUS_SEARXNG_URL` | empty | SearXNG address |

Each workspace must also switch it on in Settings → AI & research, and the `research` feature must be on.

## Email
| Variable | Default | Purpose |
|---|---|---|
| `NEXUS_MAILER` | `console` | `console` stores mail in the outbox and logs it (read it in Settings → Dev mailbox). `smtp` sends it |
| `NEXUS_SMTP_HOST` | empty | SMTP server |
| `NEXUS_SMTP_PORT` | `587` | |
| `NEXUS_SMTP_USER` | empty | |
| `NEXUS_SMTP_PASSWORD` | empty | |
| `NEXUS_SMTP_FROM` | `NexusAI <no-reply@nexusai.local>` | Sender |

## Query guard rails
| Variable | Default | Purpose |
|---|---|---|
| `NEXUS_SQL_STATEMENT_TIMEOUT_MS` | `15000` | Per-query timeout |
| `NEXUS_SQL_MAX_ROWS` | `5000` | Row cap on every query |
| `NEXUS_SQL_REPAIR_ATTEMPTS` | `2` | Extra tries when the model's SQL fails (so up to 3 in total) |

## Monitoring and logs
| Variable | Default | Purpose |
|---|---|---|
| `NEXUS_METRICS_ENABLED` | `false` | Turns on the Prometheus endpoint `GET /metrics`. While off, it returns 404 |
| `NEXUS_METRICS_TOKEN` | empty | Bearer token a scraper sends (`Authorization: Bearer <token>`). Without a token only a signed-in platform admin can read `/metrics`, and the Health tab warns about it. Use a long random value |
| `NEXUS_LOG_BUFFER_SIZE` | `2000` | How many recent log lines the API process keeps in memory for the platform-admin **Logs** tab. 100 to 50000 |

The log buffer is per process and is cleared on restart. A separately run worker has its own. See [chapter 10](10-monitoring-and-troubleshooting.md#log-buffer-caveats) for the details and a Prometheus example.

## Demo database
The demo workspace connects to a synthetic database created by `python -m app.demo.seed_demo_db`.

| Variable | Default |
|---|---|
| `NEXUS_DEMO_DATABASE_HOST` | `localhost` |
| `NEXUS_DEMO_DATABASE_PORT` | `55432` |
| `NEXUS_DEMO_DATABASE_NAME` | `nexus_demo` |
| `NEXUS_DEMO_ADMIN_USER` | `nexus` |
| `NEXUS_DEMO_ADMIN_PASSWORD` | `nexus_dev_password` |
| `NEXUS_DEMO_READONLY_USER` | `nexus_readonly` |
| `NEXUS_DEMO_READONLY_PASSWORD` | `readonly_dev_password` |

Change the passwords outside local development. Offering demo data can be turned off with the `demo_data` feature.

## Connecting databases
In **Sources → Add source**, pick the type and follow the steps: connection details, test, choose schemas, confirm.

| Type | Fields | Notes |
|---|---|---|
| PostgreSQL | host, port, database, user, password, TLS | You choose schemas |
| MySQL / MariaDB | host, port, user, password, TLS | You choose databases |
| SQL Server | host, port, database, user, password, trust certificate | You choose schemas. Use a `db_datareader`-only login |
| MongoDB | host, SRV toggle, user, password, database, auth database | Atlas: use SRV and auth database `admin`. Queries are aggregation pipelines |

Use a **read-only login** on your database. NexusAI enforces read-only itself, but the extra layer is worth it. Which engines are offered can be limited with the `connector.*` feature switches.
