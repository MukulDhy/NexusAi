# NexusAI architecture

This document describes how NexusAI is built: its components, the data model, the main request flows and the security model. It is written for engineers who will change or operate the system. For setup, see the [README](../README.md). For scope and status, see the [roadmap](roadmap.md).

## 1. System overview

```
Browser (React SPA)
   │  HTTPS, HttpOnly session cookie, X-Requested-With CSRF header, SSE for chat
   ▼
nginx (prod) / Vite proxy (dev) ── same origin ──► FastAPI API  ─────────────┐
                                                  │  routers → services      │
                                                  │  auth/tenancy deps       │
                                                  │  model gateway ──► Anthropic / OpenAI / Gemini / Groq / OpenRouter / Ollama / any OpenAI-compatible
                                                  │  web research  ──► Tavily / Brave / SearXNG (optional)
                                                  ▼                          │
                                    PostgreSQL 16 + pgvector (app DB)        │
                                    tenants, users, docs, chunks+vectors,    │
                                    runs, jobs, approvals, audit (hash chain)│
                                                  ▲                          │
                              Job worker(s) ──────┘  (in-process in dev,     │
                              SKIP LOCKED queue       separate in prod)      │
                                                                             ▼
                                              Customer databases (read-only role, READ ONLY txn)
                                              PostgreSQL, MySQL/MariaDB, SQL Server, MongoDB
                                              e.g. nexus_demo (synthetic)
```

It is one deployable backend, a modular monolith ([ADR 001](decisions/001.md)). Capabilities live in their own packages behind narrow interfaces. Connectors, model providers, search providers, embedders and storage are adapters, so each can be swapped without touching callers.

## 2. Components

| Area | Location | Responsibility |
|---|---|---|
| API layer | `app/api/routers/*` | HTTP contract, input validation (Pydantic, `extra="forbid"`), permission checks, audit calls |
| Auth & tenancy | `app/api/deps.py`, `app/security/*` | Session lookup, CSRF, rate limiting, active-workspace resolution, RBAC (`require(Perm.X)`), cross-tenant 404s |
| Error contract | `app/api/errors.py` | `{code, message, request_id, retryable, details}`; no stack traces or internals leak |
| Feature switches | `app/features.py`, `app/api/routers/features.py` | Registry of switchable features, platform and workspace layers, the `feature_gate` route dependency (§4.7) |
| Model gateway | `app/ai/gateway.py`, `app/api/routers/ai_keys.py` | Provider adapters, fast/smart routing, a user's personal provider key when they have one (§4.8), structured JSON output validated by Pydantic (harmless slips are tidied, then one repair retry), fallback on transient errors, an output limit of 8,000 tokens per call (`MAX_TOKENS`), per-run call budget (16 for a question, 60 for dashboard generation, 120 for a report), cost metering |
| Orchestrator | `app/ai/orchestrator.py` | Plans and executes an investigation, then synthesizes and verifies the answer (§4.2) |
| Question brief | `app/ai/brief.py` | How the question was read (goal, metric, period, filters), the default period, and the table and document lists the planner sees |
| SQL agent | `app/ai/sql_agent.py`, `app/connectors/policy.py`, `sql_safety.py`, `mongo_safety.py` | Schema selection, NL→SQL (PostgreSQL, MySQL, T-SQL) or NL→Mongo pipeline, policy validation, bounded repair, execution |
| Query checks | `app/ai/query_check.py`, `app/ai/arithmetic.py` | Finds queries that would run but give a wrong number (cancelled records, wrong joins, rows counted twice, cut-off last day), and works out totals and time spans in code |
| Generated UI | `app/ai/genui.py`, `frontend/src/components/GenUI.tsx` | Validates the visual blocks a model proposes and labels where their figures come from (§4.10) |
| Developer trace | `app/ai/trace.py`, `frontend/src/components/DevPanel.tsx` | Records prompts, SQL, results and log lines of one question (§4.11) |
| Retrieval | `app/ai/retrieval.py`, `app/ai/embeddings.py`, `app/ingestion/*` | Parsing, chunking, embeddings, hybrid search with ACL filtering |
| Analytics & charts | `app/ai/analytics.py`, `app/ai/charts.py` | Deterministic statistics (describe, trend/anomaly, linear forecast with interval) and chart specs built from real rows |
| Research | `app/ai/research.py` | Search adapters, SSRF-safe page fetching, untrusted-content handling |
| Jobs | `app/services/jobs.py`, `app/worker.py` | Durable queue: idempotency keys, retries with backoff, stale-lock recovery, cooperative cancellation, progress |
| Domain services | `app/services/*` | Documents, connections, chat streaming, reports, dashboards, automations, approvals, plans/quotas, mail outbox, retention, audit |
| Evaluations | `app/evals/*` | Versioned datasets and a runner for the policy, retrieval, SQL, RAG and agent suites |
| Frontend | `frontend/src` | Landing page, sign-in and sign-up, setup wizard, and 20 routes under `/app` (including the Admin console at `/app/admin-console`); TanStack Query for server state; Recharts charts and Mermaid diagrams. Navigation and pages follow the effective feature switches and the user's permissions |

## 3. Data model

All tenant-owned tables carry `org_id`. Every query is scoped by the server-resolved workspace, never by a client-supplied org id.

- **Identity:** `organizations`, `users`, `memberships(role)`, `invitations` (hashed tokens), `sessions` (hashed tokens, active org), `auth_tokens` (verify/reset, hashed, single use).
- **Sources:** `connections` (config without secrets, `secret_encrypted` with Fernet/HKDF, `allowed` table/column allow-list, `access_roles`, health), `connection_health_checks` (one row per manual check or schema sync: ok, latency, safe message, source; the latest 200 per connection are kept; migration 0005), `schema_snapshots` (versioned schema + diff), `semantic_notes` (glossary: metrics, tables, columns).
- **Knowledge:** `documents` (lineage + version + `is_current`, `access_roles`, status), `chunks` (text, page/section metadata, `vector` embedding with its model name, generated `tsvector` with a GIN index).
- **Conversations:** `conversations` (private to their author, pinned `source_ids`), `messages` (content + JSON payload: brief, steps, SQL artifacts, generated UI blocks, citations, analysis, verification, usage; `trace` holds the developer trace, migration 0006).
- **Execution & cost:** `runs` (with `request_id`), `tool_calls` (with `error_code` and `retries`), `model_calls` (tokens, cost, latency, prompt version), `usage_events` (idempotent), `billing_events`.
- **Work:** `jobs` (with `request_id` and a per-attempt `history`), `approvals`, `automations`, `notifications`, `email_outbox`.
- **AI keys:** `user_ai_keys` (one row per user and provider: Fernet-encrypted key, hint, base URL, fast and smart model, active flag). Added in migration 0002.
- **Platform:** `platform_settings` (key, JSON value, updated_by): platform-wide feature overrides. Not tenant-owned, so it has no `org_id`. Migration 0004. Workspace overrides live in `organizations.settings["features"]`.
- **Insights:** `dashboards`, `widgets` (validated SQL, chart spec, layout, last result), `reports` (markdown + artifacts).
- **Governance:** `audit_events` is append-only. A DB trigger rejects UPDATE, DELETE and TRUNCATE. Each row stores `prev_hash` and `hash` for a per-org SHA-256 chain, which `GET /v1/audit/verify` checks. Also `eval_runs`, which carry an `org_id` since migration 0003, so a workspace sees only its own runs (older runs that couldn't be attributed are visible to nobody).

The schema is managed by Alembic (`backend/alembic/versions`): `0001_initial_schema`, `0002_user_ai_keys`, `0003_eval_run_org`, `0004_platform_settings`, `0005_observability`, `0006_message_trace`. Migration 0005 adds `runs.request_id`, `jobs.request_id` and `jobs.history`, `tool_calls.error_code` and `retries`, the `connection_health_checks` table, and indexes on request ids and on `runs(org_id, started_at)`. Migration 0006 adds `messages.trace`.

## 4. Key flows

### 4.1 Request lifecycle
1. The middleware assigns a request id, records metrics and sets security headers.
2. `get_auth` resolves the cookie (or Bearer) session, enforces the CSRF header on unsafe cookie requests, and applies the per-user rate limit. Login, register and password-reset routes apply a per-client-IP limit (`auth_rate_limit_per_minute`) instead.
3. `get_tenant` resolves the active workspace from the session and re-checks membership on every request. `require(perm)` checks the role's permissions. Routers of switchable features also carry `feature_gate(key)`, which returns 403 `feature_disabled` when the feature is off for the workspace.
4. `get_owned` loads resources by `(id, org_id)`. A resource in another org returns 404, never 403, so ids can't be probed.
5. The route mutates and writes audit events. The DB session commits *before* the response is sent (`Depends(get_db, scope="function")`), so a success response always means the write persisted.

### 4.2 Asking a question (chat)
`POST /v1/conversations/{id}/messages` returns Server-Sent Events: `run`, then `step`* `artifact`* `token`* (and `trace`* for people who may see the developer panel), then `done`. Artifacts are the brief, query results and generated UI blocks.

1. **Quota and budget**: checked before any model call.
2. **Fast path**: greetings are answered without planning.
3. **Plan** (fast model, JSON schema): the intent is one of chitchat, data, documents, research, mixed, general, clarify or out_of_scope. The plan has up to 5 tasks, each with a tool (`sql`, `schema`, `docs`, `web`) and the tasks it depends on, plus requested analyses and whether something should be drawn. It also returns the **brief** and what is **missing**. Destructive requests are refused.
   - If the main fact is missing, the server stops before any query and names the gap.
   - `general` requests (explanations, diagrams, charts of numbers the user typed) are answered without company data. This applies to chat only, not to reports or evaluations.
   - When web research is on, the planner is told to use it for outside facts. If the web is the only source chosen, the first question always searches, whatever the planner says.
4. **Authorize in code**: each task is checked against the caller's permitted sources (role access, pinned sources, connection status, the workspace web toggle, provider availability). The model never grants access.
5. **Execute** (thread pool): independent tasks run in parallel. A task that depends on another starts when that one is done and receives its result; if there is none, it is skipped instead of guessed.
   - *SQL*: select relevant tables from the permitted schema. The smart model writes SQL. The policy gate allows only a single SELECT, blocks forbidden functions and nodes, enforces the table and column allow-lists (CTE names count as local only when scope analysis resolves them to a CTE, so a CTE that reads a restricted table is still checked), rejects whole-row references such as `to_jsonb(t)`, expands `*` to permitted columns only, and adds a LIMIT (a top-level LIMIT or TOP on SQL Server and MySQL, a wrapper elsewhere). The statement then runs in a READ ONLY transaction with a timeout. On an error, repair is bounded at 1 + `sql_repair_attempts` tries. Before the first run, `query_check.py` looks for likely mistakes and the model gets one chance to correct them; wrong joins are rejected outright.
   - *Schema*: lists permitted tables and columns from the stored snapshot. No query is sent.
   - *Docs*: hybrid retrieval (pgvector cosine + Postgres full-text, fused with reciprocal rank fusion, ACL filtered in SQL). A grader checks relevance. If the passages are weak, the query is rewritten and retried once (corrective retrieval).
   - *Web*: only the short query goes to the search provider. Pages are fetched with SSRF protection and wrapped as untrusted data.
6. **Analytics**: statistics computed in Python from the returned rows. These numbers come from code, not the model.
7. **Synthesis** (smart model, streamed): the answer must cite `[Q#]` queries, `[A#]` analyses, `[D#]` documents and `[W#]` web sources. External and internal evidence are labelled separately.
8. **Verification**: citations to non-existent evidence are stripped. Numbers in the answer that don't appear in any evidence are flagged to the user. With no evidence, the agent abstains rather than guessing.
9. **Draw** (only when a visual was asked for or helps): see §4.10. A failure here never costs the user the written answer.
10. **Persist**: the message payload, run, tool calls, model calls, usage and an `ai.query` audit event with the executed SQL.

Cancellation sets `runs.cancel_requested`. The worker checks it between steps and still emits `done` with status `cancelled`. Edit and regenerate delete the later messages and re-run.

With **no model configured**, document questions return the top retrieved passages verbatim, labelled as such, and nothing is synthesized.

### 4.3 Document ingestion
Upload stores the file (size limit; duplicates detected by content hash per lineage) and enqueues `ingest_document`. The worker parses it (PDF, DOCX, MD, TXT, CSV, XLSX), chunks it (about 1,100 characters with 150 overlap, keeping page and section metadata), embeds the chunks and marks the document `indexed`. Failures are recorded with a safe message, and you can retry or cancel. Replacing a document creates a new version. Earlier versions stay out of retrieval but remain in history.

### 4.4 Background jobs
Jobs are claimed with `SELECT … FOR UPDATE SKIP LOCKED`. Each job has an idempotency key, so enqueueing the same key twice returns the existing job; scheduled occurrences use `auto:{automation}:{occurrence}`. Transient failures back off (5 s × 2ⁿ, capped at 5 min) up to `max_attempts`. Jobs locked for more than 15 minutes are recovered. Periodic loops deliver the mail outbox, schedule due automations and run the daily retention sweep. Approvals expire lazily: pending requests past their expiry are marked expired whenever approvals are listed or decided, so an expired request can never be approved.

### 4.5 Approvals and external actions
These actions create an `approval` with destination, details, risks and an expiry instead of executing:
- emailing a report
- activating an automation

Only owners and admins can decide, and not on their own requests unless they are an owner. Execution happens once, guarded by `executed_at`. Rejected, expired or cancelled approvals never execute.

The approver approves a specific state, and execution checks it is unchanged:
- A report send stores a SHA-256 of the report content in the approval. If the report was edited or regenerated since, the send fails and a new approval is needed.
- An automation activation runs only if the automation is still `pending_approval` for that same approval. Changing the schedule or content of a pending automation cancels the pending request.

Creating an approval requires the `approvals` feature to be on.

### 4.6 Reports, dashboards, automations
- **Reports** run as a job: plan sections, run the orchestrator per section, then write an executive summary. Content is markdown with `<!-- chart:S1-Q1 -->` markers that resolve to stored SQL artifacts. Export to MD, HTML or DOCX.
- **Dashboard widgets** store validated SQL. A refresh re-runs it through the same policy gate, applying the dashboard date range (validated as `YYYY-MM-DD`) to the widget's date column. The last result is stored once and shared, so every read filters it per viewer: someone without access to the widget's source gets no SQL or rows, and a refresh by such a viewer leaves the stored result alone. Exports include only widgets the viewer can read. "Generate" plans widgets with the model and keeps only those whose SQL runs. A query behind a chat answer can be saved as a widget with the chart type that was shown (a type dashboards don't have, such as radar, falls back to one that fits the data).
- **Automations** (scheduled report, metric alert) use cron with a minimum interval of 1 hour. Each occurrence is enqueued once by idempotency key. Recipients must still be members at send time. The interval check inspects many consecutive occurrences, so patterns such as `*/30 9 * * *` are rejected. Runs are skipped if the workspace is deleted or the `automations` feature is off.

### 4.7 Feature switches
`app/features.py` holds a registry of 20 features (key, label, description, group, optional parent). State comes from two layers:

- **Platform:** `backend/config/features.json` (or `NEXUS_FEATURES_FILE`), re-read when its modification time changes, overridden per key by the `platform_settings` row. A missing or invalid file means registry defaults (all on except `developer_panel`).
- **Workspace:** `organizations.settings["features"]`, editable by roles with `features.manage` (owner, admin).

`effective = platform AND workspace`, and a `connector.*` feature also needs its parent `data_connections`. `feature_gate(key)` is a route dependency that returns 403 `feature_disabled`. Services call `ensure_enabled` / `is_enabled` where work runs without a request: report and dashboard generation, evaluation runs, scheduled automation runs, approval creation, and the orchestrator's web tool. `GET /v1/org` returns the effective map so the frontend can hide navigation, wrap pages in a `Gate`, and skip wizard steps. Changes are audited as `feature.updated`. See [guide chapter 8](guide/08-admin-console-and-feature-switches.md) and [ADR 008](decisions/008-feature-switches.md).

### 4.8 Personal AI keys
A user stores a provider key (Claude, OpenAI, Gemini, Groq, OpenRouter, or an Ollama address) through `/v1/me/ai-keys`. The key is encrypted with the same Fernet/HKDF scheme as data-source passwords and is never returned (only a four-character hint). When a run starts, the gateway loads the requesting user's active key, if any, and uses it for every model call of that run, in any workspace. Without one, it falls back to the deployment's configured provider. The OpenAI adapter sends `max_completion_tokens` to `api.openai.com` (newer models reject `max_tokens`) and `api.groq.com` (deprecated there) and `max_tokens` to compatible servers. Custom base URLs must be http(s), carry no credentials, and not resolve to link-local, unspecified or multicast addresses, and can be disabled with `NEXUS_AI_ALLOW_CUSTOM_BASE_URLS=false`. See [ADR 009](decisions/009-personal-ai-keys.md).

### 4.9 Data connectors
Each engine is a connector (`app/connectors/`). `config.schemas` holds the schemas (or databases, for MySQL and MongoDB) the client chose. Introspection, prompts and validation see only those. See [ADR 007](decisions/007-multi-database-connectors.md).

### 4.10 Generated UI
The model returns data for known block types (chart, diagram, stats, table, timeline, cards, checklist, form), never markup. `genui.py` validates each block on its own and drops the ones that cannot be trusted. Every block with figures gets an `origin`, decided by the server: `query` (the executed rows of a query; the model only names the columns), `provided` (every figure is in what the user wrote or in the evidence) or `ai` (calculated or estimated, and labelled so in the UI). When real query results exist, a chart of made-up figures is dropped. Mermaid source is limited to known diagram types, without config directives or link handlers.

### 4.11 Developer panel
With the `developer_panel` switch on, questions from people with `ai.configure` (owners and admins) are traced: every model call with its prompt, every query with up to 20 rows, searches, and redacted log lines. Entries stream as `trace` events, are saved in `messages.trace` and are read back with `GET /v1/messages/{id}/trace`, for the caller's own answers only. The size of a trace is capped.

## 5. Security model

| Threat | Control |
|---|---|
| Cross-tenant access | Org resolved server-side from the session; every query filtered by `org_id` (including evaluation runs); 404 on foreign ids; tests in `test_tenancy.py` and `test_review_fixes.py` |
| Privilege escalation | Code-level RBAC (`ROLE_PERMS`); a role can only assign roles below its own (owners excepted); last-owner protection |
| Destructive or exfiltrating SQL | sqlglot policy (single SELECT, function deny-list, allow-lists with CTE-aware table resolution, no whole-row references, star expansion over permitted columns only) → READ ONLY transaction + timeout → SELECT-only DB role recommended |
| Credential exposure | Data-source passwords and personal AI keys encrypted at rest (Fernet, key derived from `NEXUS_SECRET_KEY` with HKDF), never returned by the API, never placed in prompts; logs pass through a redacting formatter |
| Prompt injection | Retrieved documents and web pages are delimited as untrusted data; tools are authorized in code; external actions require human approval |
| SSRF via research | URL scheme and host checks; private, loopback and link-local addresses blocked after DNS resolution; size and time limits |
| Stale or tampered approvals | Report content hash and automation state are re-checked at execution (§4.5) |
| Cached data shown to the wrong viewer | Dashboard widget results are filtered per viewer on read, export and refresh |
| Spreadsheet formula injection | Audit CSV export prefixes cells starting with `=`, `+`, `-`, `@`, tab or CR |
| Metadata or internal services via model addresses | Personal model server URLs are validated and link-local addresses rejected (checked at save time only) |
| Session attacks | HttpOnly, SameSite=Lax cookies (Secure in production); only token hashes stored; CSRF header; login lockout after 8 failures for 15 min; per-IP limit on register, login and password reset; no account enumeration on login or reset; password change revokes other sessions |
| Duplicate side effects on retry | Idempotency keys on jobs, usage events, plan changes and automation occurrences; `executed_at` on approvals |
| Tampering with history | Append-only audit table (DB trigger) + per-org hash chain verification |
| Runaway cost | Plan quotas checked before work; monthly budget; per-run model-call budget; usage metering by model |

## 6. Observability
Code: `app/observability.py` (request ids, redaction, log buffer, process metrics), `app/services/metrics.py` (workspace queries), `app/services/health.py` (checks), `app/api/routers/diagnostics.py` and `audit_logs.py` (endpoints). Frontend: `frontend/src/pages/Admin.tsx` and `pages/admin/*`. User-facing description: [guide chapter 10](guide/10-monitoring-and-troubleshooting.md).

**Request id.** The middleware assigns an `X-Request-ID` (or accepts the caller's, cut to 64 characters) and keeps it in a context variable. It appears in the response header, in error bodies (the UI shows it as "Reference"), in every log line, and is stored on `runs`, `jobs` and `audit_events`. `jobs.enqueue` copies the current id onto the job, and the worker restores it before running the handler, so a background job's logs and audit rows carry the id of the request that started it.

**Logs.** JSON lines to standard output with secrets redacted. A `LogBuffer` handler also keeps the latest `NEXUS_LOG_BUFFER_SIZE` INFO+ records of that process in a ring buffer, redacted again (secrets, connection strings, bearer tokens, email addresses) before storage. It serves `GET /v1/platform/logs` and the log part of request lookup for platform admins. It is per process, so a separate worker process has its own buffer and the API cannot see it.

**Metrics.**
- Process: request count, 4xx/5xx counters, p50/p95 over the last 2000 requests, and per route group over the last 500 (route paths collapsed to two segments, so no ids or query strings are recorded). In memory, reset on restart.
- Workspace: computed from `runs`, `tool_calls`, `model_calls`, `jobs`, `documents`, `approvals`, `automations` and `audit_events` by `services/metrics.py`, every query filtered by `org_id`. Only counts, timings, costs and error codes are returned.
- Tool calls record an `error_code` (`no_schema`, `unanswerable`, `policy_violation`, `query_error`, `connector_error`, `model_error`, `internal_error`, `search_error`) and the number of repair retries. Blocked queries keep only the policy message in `output.policy_rejections`, which feeds the policy rejection view.
- Prometheus: `GET /metrics` (API root, not `/v1`). 404 unless `NEXUS_METRICS_ENABLED`, then a bearer `NEXUS_METRICS_TOKEN` or a platform-admin session.

**Traces and the debug bundle.** `GET /v1/admin/runs/{id}` merges tool calls and model calls into one timeline ordered by offset from the run start. The bundle endpoint removes question text, answers, result rows, emails and secret-looking keys.

**Health.** `run_checks` covers database, migrations, worker, storage, AI provider, search provider, mailer and feature file (plus a configuration check for platform admins). Each worker loop writes a heartbeat row (`platform_settings`, key prefix `worker:`), which is how the API knows a worker is alive. Connection health is recorded in `connection_health_checks` on manual checks and schema syncs only.

**Jobs.** Each attempt appends to `jobs.history` (attempt, worker, start, end, outcome, error), keeping the last 20. A running job whose lock is older than 15 minutes is reported as stale and re-queued by the worker.

**Audit.** The hash chain and the append-only trigger are unchanged. Added: filters (including request id and a set of sensitive actions), a change diff computed from `before`/`after` or `from`/`to` details, an activity summary, request-id lookup, a recorded verification result in `organizations.settings`, and CSV or JSON export. Sign-in events carry no organisation, so the workspace summary counts them through membership. Failed sign-ins for unknown emails are not written.

`GET /health` and `GET /ready` (with a DB check) serve load balancers. Jobs are visible to owners and admins in full and to other members only for jobs they created. An OpenTelemetry exporter is deferred.
