# 4. Configuration

All settings are environment variables with the `NEXUS_` prefix. Copy [.env.example](../../.env.example) to `.env`. Every value has a safe development default.

## Core
| Variable | Purpose |
|---|---|
| `NEXUS_ENV` | `development`, `test` or `production` |
| `NEXUS_DATABASE_URL` | App database connection string |
| `NEXUS_SECRET_KEY` | Required in production (32+ chars). Encrypts data-source passwords. |
| `NEXUS_PUBLIC_APP_URL` | Used in email links |
| `NEXUS_COOKIE_SECURE` | Must be `true` in production |
| `NEXUS_CORS_ORIGINS` | Allowed browser origins |
| `NEXUS_MAX_UPLOAD_MB` | Upload size limit (default 25) |
| `NEXUS_RUN_WORKER_IN_PROCESS` | `false` when running separate workers |
| `NEXUS_STORAGE_DIR` | Where uploaded documents are stored |

Generate a secret key: `python -c "import secrets; print(secrets.token_urlsafe(48))"`

## AI providers
**Per user (recommended):** each user adds a key in **Settings → AI keys**.

| Provider | Needs | Notes |
|---|---|---|
| Claude (Anthropic) | API key | Official SDK |
| OpenAI | API key | |
| Google Gemini | API key | Via Google's OpenAI-compatible endpoint |
| OpenRouter | API key | Many models behind one key |
| Ollama | Server address (http/https) | Self-hosted, no key needed |

Keys are encrypted, never shown again, and used only for their owner. Only Anthropic models have built-in prices. Other providers are metered for tokens at $0 cost, so budgets don't limit them.

**Server-wide fallback (optional)**, used when a user has no key:
`NEXUS_ANTHROPIC_API_KEY`, `NEXUS_OPENAI_API_KEY`, `NEXUS_OPENAI_BASE_URL`, `NEXUS_COMPAT_BASE_URL` / `NEXUS_COMPAT_API_KEY` / `NEXUS_COMPAT_MODELS` (Ollama, vLLM, LM Studio), `NEXUS_MODEL_SMART`, `NEXUS_MODEL_FAST` (format `provider:model`).

`NEXUS_AI_ALLOW_CUSTOM_BASE_URLS` (default `true`): lets users point Ollama at any address the server can reach. Turn it **off** on shared deployments where the server can reach internal services.

**Embeddings:** `NEXUS_EMBEDDING_MODEL` is `hash` (offline default, weaker recall), `openai:text-embedding-3-small` or `compat:<model>`. Changing it requires re-indexing documents. Embeddings use this server setting, not personal keys.

## Web research (optional)
`NEXUS_SEARCH_PROVIDER` (`tavily`, `brave` or `searxng`) plus `NEXUS_TAVILY_API_KEY`, `NEXUS_BRAVE_API_KEY` or `NEXUS_SEARXNG_URL`. Each workspace must also switch it on in Settings → AI & research.

## Email
`NEXUS_MAILER=console` (default; mail goes to the dev mailbox and log) or `smtp` with `NEXUS_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_FROM`.

## Query guard rails
| Variable | Default |
|---|---|
| `NEXUS_SQL_STATEMENT_TIMEOUT_MS` | 15000 |
| `NEXUS_SQL_MAX_ROWS` | 5000 |
| `NEXUS_SQL_REPAIR_ATTEMPTS` | 2 |
| `NEXUS_RATE_LIMIT_PER_MINUTE` | 120 |

## Connecting databases
In **Sources → Add source**, pick the type and follow the steps: connection details, test, choose schemas, confirm.

| Type | Fields | Notes |
|---|---|---|
| PostgreSQL | host, port, database, user, password, TLS | You choose schemas |
| MySQL / MariaDB | host, port, user, password, TLS | You choose databases |
| SQL Server | host, port, database, user, password, trust certificate | You choose schemas. Use a `db_datareader`-only login. |
| MongoDB | host, SRV toggle, user, password, database, auth database | Atlas: use SRV and auth database `admin`. Queries are aggregation pipelines. |

Use a **read-only login** on your database. NexusAI enforces read-only itself, but the extra layer is worth it.

## Demo database
`NEXUS_DEMO_DATABASE_HOST`, `NEXUS_DEMO_DATABASE_PORT`, `NEXUS_DEMO_READONLY_PASSWORD`. Change the password outside local development.
