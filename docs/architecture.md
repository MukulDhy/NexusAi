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
                                                  │  model gateway ──► Anthropic / OpenAI / OpenAI-compatible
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
                                              e.g. nexus_demo (synthetic)
```

It is one deployable backend, a modular monolith ([ADR 001](decisions/001.md)). Capabilities live in their own packages behind narrow interfaces. Connectors, model providers, search providers, embedders and storage are adapters, so each can be swapped without touching callers.

## 2. Components

| Area | Location | Responsibility |
|---|---|---|
| API layer | `app/api/routers/*` | HTTP contract, input validation (Pydantic, `extra="forbid"`), permission checks, audit calls |
| Auth & tenancy | `app/api/deps.py`, `app/security/*` | Session lookup, CSRF, rate limiting, active-workspace resolution, RBAC (`require(Perm.X)`), cross-tenant 404s |
| Error contract | `app/api/errors.py` | `{code, message, request_id, retryable, details}`; no stack traces or internals leak |
| Model gateway | `app/ai/gateway.py` | Provider adapters, fast/smart routing, structured JSON output validated by Pydantic (one repair retry), fallback on transient errors, per-run call budget, cost metering |
| Orchestrator | `app/ai/orchestrator.py` | Plans and executes an investigation, then synthesizes and verifies the answer (§4.2) |
| SQL agent | `app/ai/sql_agent.py`, `app/connectors/policy.py`, `sql_safety.py`, `mongo_safety.py` | Schema selection, NL→SQL (PostgreSQL, MySQL, T-SQL) or NL→Mongo pipeline, policy validation, bounded repair, execution |
| Retrieval | `app/ai/retrieval.py`, `app/ai/embeddings.py`, `app/ingestion/*` | Parsing, chunking, embeddings, hybrid search with ACL filtering |
| Analytics & charts | `app/ai/analytics.py`, `app/ai/charts.py` | Deterministic statistics (describe, trend/anomaly, linear forecast with interval) and chart specs built from real rows |
| Research | `app/ai/research.py` | Search adapters, SSRF-safe page fetching, untrusted-content handling |
| Jobs | `app/services/jobs.py`, `app/worker.py` | Durable queue: idempotency keys, retries with backoff, stale-lock recovery, cooperative cancellation, progress |
| Domain services | `app/services/*` | Documents, connections, chat streaming, reports, dashboards, automations, approvals, plans/quotas, mail outbox, retention, audit |
| Evaluations | `app/evals/*` | Versioned datasets and a runner for the policy, retrieval, SQL, RAG and agent suites |
| Frontend | `frontend/src` | 27 routes covering the 22 specified product areas; TanStack Query for server state; Recharts charts |

## 3. Data model

All tenant-owned tables carry `org_id`. Every query is scoped by the server-resolved workspace, never by a client-supplied org id.

- **Identity:** `organizations`, `users`, `memberships(role)`, `invitations` (hashed tokens), `sessions` (hashed tokens, active org), `auth_tokens` (verify/reset, hashed, single use).
- **Sources:** `connections` (config without secrets, `secret_encrypted` with Fernet/HKDF, `allowed` table/column allow-list, `access_roles`, health), `schema_snapshots` (versioned schema + diff), `semantic_notes` (glossary: metrics, tables, columns).
- **Knowledge:** `documents` (lineage + version + `is_current`, `access_roles`, status), `chunks` (text, page/section metadata, `vector` embedding with its model name, generated `tsvector` with a GIN index).
- **Conversations:** `conversations` (private to their author, pinned `source_ids`), `messages` (content + JSON payload: steps, SQL artifacts, citations, analysis, verification, usage).
- **Execution & cost:** `runs`, `tool_calls`, `model_calls` (tokens, cost, latency, prompt version), `usage_events` (idempotent), `billing_events`.
- **Work:** `jobs`, `approvals`, `automations`, `notifications`, `email_outbox`.
- **Insights:** `dashboards`, `widgets` (validated SQL, chart spec, layout, last result), `reports` (markdown + artifacts).
- **Governance:** `audit_events` is append-only. A DB trigger rejects UPDATE, DELETE and TRUNCATE. Each row stores `prev_hash` and `hash` for a per-org SHA-256 chain, which `GET /v1/audit/verify` checks. Also `eval_runs`.

The schema is managed by Alembic (`backend/alembic/versions`).

## 4. Key flows

### 4.1 Request lifecycle
1. The middleware assigns a request id, records metrics and sets security headers.
2. `get_auth` resolves the cookie (or Bearer) session, enforces the CSRF header on unsafe cookie requests, and applies the per-user rate limit.
3. `get_tenant` resolves the active workspace from the session and re-checks membership on every request. `require(perm)` checks the role's permissions.
4. `get_owned` loads resources by `(id, org_id)`. A resource in another org returns 404, never 403, so ids can't be probed.
5. The route mutates and writes audit events. The DB session commits *before* the response is sent (`Depends(get_db, scope="function")`), so a success response always means the write persisted.

### 4.2 Asking a question (chat)
`POST /v1/conversations/{id}/messages` returns Server-Sent Events: `run`, then `step`* `artifact`* `token`*, then `done`.

1. **Quota and budget**: checked before any model call.
2. **Fast path**: greetings are answered without planning.
3. **Plan** (fast model, JSON schema): the intent is one of chitchat, data, documents, research, mixed, clarify or out_of_scope. The plan has up to 5 tasks, each with a tool (`sql`, `docs`, `web`), plus requested analyses. Destructive requests are refused.
4. **Authorize in code**: each task is checked against the caller's permitted sources (role access, pinned sources, connection status, the workspace web toggle, provider availability). The model never grants access.
5. **Execute in parallel** (thread pool):
   - *SQL*: select relevant tables from the permitted schema. The smart model writes SQL. The policy gate allows only a single SELECT, blocks forbidden functions and nodes, enforces the table and column allow-lists, expands `*` to permitted columns only, and adds a LIMIT. The statement then runs in a READ ONLY transaction with a timeout. On an error, repair is bounded at 1 + `sql_repair_attempts` tries.
   - *Docs*: hybrid retrieval (pgvector cosine + Postgres full-text, fused with reciprocal rank fusion, ACL filtered in SQL). A grader checks relevance. If the passages are weak, the query is rewritten and retried once (corrective retrieval).
   - *Web*: only the short query goes to the search provider. Pages are fetched with SSRF protection and wrapped as untrusted data.
6. **Analytics**: statistics computed in Python from the returned rows. These numbers come from code, not the model.
7. **Synthesis** (smart model, streamed): the answer must cite `[Q#]` queries, `[A#]` analyses, `[D#]` documents and `[W#]` web sources. External and internal evidence are labelled separately.
8. **Verification**: citations to non-existent evidence are stripped. Numbers in the answer that don't appear in any evidence are flagged to the user. With no evidence, the agent abstains rather than guessing.
9. **Persist**: the message payload, run, tool calls, model calls, usage and an `ai.query` audit event with the executed SQL.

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

### 4.6 Reports, dashboards, automations
- **Reports** run as a job: plan sections, run the orchestrator per section, then write an executive summary. Content is markdown with `<!-- chart:S1-Q1 -->` markers that resolve to stored SQL artifacts. Export to MD, HTML or DOCX.
- **Dashboard widgets** store validated SQL. A refresh re-runs it through the same policy gate, applying the dashboard date range to the widget's date column. "Generate" plans widgets with the model and keeps only those whose SQL runs.
- **Automations** (scheduled report, metric alert) use cron with a minimum interval of 1 hour. Each occurrence is enqueued once by idempotency key. Recipients must still be members at send time.

## 5. Security model

| Threat | Control |
|---|---|
| Cross-tenant access | Org resolved server-side from the session; every query filtered by `org_id`; 404 on foreign ids; tests in `test_tenancy.py` |
| Privilege escalation | Code-level RBAC (`ROLE_PERMS`); a role can only assign roles below its own (owners excepted); last-owner protection |
| Destructive or exfiltrating SQL | sqlglot policy (single SELECT, function deny-list, allow-lists, star expansion over permitted columns only) → READ ONLY transaction + timeout → SELECT-only DB role recommended |
| Credential exposure | Data-source passwords encrypted at rest (Fernet, key derived from `NEXUS_SECRET_KEY` with HKDF), never returned by the API, never placed in prompts; logs pass through a redacting formatter |
| Prompt injection | Retrieved documents and web pages are delimited as untrusted data; tools are authorized in code; external actions require human approval |
| SSRF via research | URL scheme and host checks; private, loopback and link-local addresses blocked after DNS resolution; size and time limits |
| Session attacks | HttpOnly, SameSite=Lax cookies (Secure in production); only token hashes stored; CSRF header; login lockout after 8 failures for 15 min; no account enumeration on login or reset; password change revokes other sessions |
| Duplicate side effects on retry | Idempotency keys on jobs, usage events, plan changes and automation occurrences; `executed_at` on approvals |
| Tampering with history | Append-only audit table (DB trigger) + per-org hash chain verification |
| Runaway cost | Plan quotas checked before work; monthly budget; per-run model-call budget; usage metering by model |

## 6. Observability
Every request has an `X-Request-ID`, which also appears in error bodies and audit events. Logs are JSON with secrets redacted. Runs record latency, time to first token, cost and status. Tool and model calls are traced per run (**Monitoring → Runs & traces**). `GET /health` and `GET /ready` (with a DB check) serve load balancers. Process metrics are exposed in the admin overview. A Prometheus/OpenTelemetry exporter is deferred.
