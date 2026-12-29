# NexusAI roadmap and status

This page tracks the phased plan, what is implemented and verified, and what is deliberately incomplete. It is kept honest: anything not listed as verified has not been exercised end to end.

## Phases

| Phase | Scope | Status |
|---|---|---|
| R1: Foundation | Auth, workspaces, RBAC, tenancy isolation, PostgreSQL connections with schema discovery, NL→SQL with safety controls, chat with streaming, cancel, edit, regenerate and feedback, document RAG with citations, audit log, quotas | Implemented |
| Beta | Agent orchestration with planning and corrective retrieval, multi-source synthesis, deterministic analytics and forecasting, charts, dashboards, reports with export, automations, approvals, web research, model gateway management, background jobs, admin monitoring, evaluations | Implemented |
| Post-beta | Multi-database connectors with client-chosen schemas, personal per-user AI keys, redesigned frontend (landing page, setup wizard), security and correctness hardening from code review, and the admin console with platform and workspace feature switches | Implemented |
| Post-beta: operations | Dark mode (default), database connection guide, and expanded monitoring: tabbed Monitoring page, run traces and debug bundles, request-id lookup, health checks, job attempt history, connection health history, audit filters, summary, verify and export, platform logs, optional Prometheus endpoint (migration 0005) | Implemented |
| Post-beta: smarter chat | Question brief with a default period, missing-data answers, tasks that depend on each other, query checks before running, generated charts, diagrams and forms, saving those charts to dashboards, developer panel (migration 0006), Groq, optional suggested questions | Implemented |
| R3 | Knowledge graph, multimodal (OCR and image understanding), analytics code sandbox, MCP/external integrations | Deferred (see below) |

## Verification performed

- **Backend test suite:** 367 passed, 3 skipped against PostgreSQL with a deterministic fake model. They cover auth flows, tenant isolation, SQL policy (including the CTE and whole-row cases), the MySQL, SQL Server and MongoDB safety layers and query shaping, personal AI keys, document ingestion and versioning, chat orchestration (including abstention, refusal, bounded repair and multi-source answers), approvals and their integrity checks, automation exactly-once scheduling, dashboards and per-viewer filtering, reports, billing idempotency, audit immutability, job visibility, evaluation scoping, and feature switches (platform, workspace, 403 `feature_disabled`). Newer tests cover the question brief, missing data, dependent tasks, query checks, generated visuals and saving them to a dashboard, web research routing, and the developer trace. `test_observability.py` (16 tests) covers log redaction, platform-only logs, run traces, request-id lookup and the debug bundle, metric shapes, SQL policy rejection counts (without leaking SQL), workspace isolation, role limits on diagnostics, the `audit_log` switch on the new audit endpoints, job history and stale locks, connection health history, health checks, audit filters, summary, detail, export and verification, sign-in counts scoped to members, platform system and lookup, and the Prometheus endpoint (off by default, protected). The 3 skipped tests are live-connector tests that need `NEXUS_LIVE_MYSQL`, `NEXUS_LIVE_MSSQL` and `NEXUS_LIVE_MONGO`.
- **Frontend:** `tsc` typecheck and production build pass.
- **End-to-end smoke test** through the dev proxy, without a model provider: register, then create a workspace with demo data. Schema discovery runs (10 tables), a manual query executes and a DELETE is rejected. Seven documents are indexed. Chat streams cited passages in no-model mode. A dashboard widget is built from SQL and the layout is saved. Audit chain verification and the billing and admin endpoints all respond.
- **Docker:** `docker compose --profile full up` builds and starts db, api, worker and web. The same smoke test passes through nginx on :8080, with migrations applied by the API container and documents indexed by the separate worker container. A first start on an empty volume was checked as well.
- **Browser check** (headless Chrome, a stand-in model, once by hand): sign in, a generated pie chart, the developer panel, saving the chart to a dashboard, and opening each main page without browser errors.

## Not yet verified

- MySQL, SQL Server and MongoDB against live servers (the live tests are skipped unless configured). Query shaping and safety are covered by unit tests.
- Answers from a live LLM provider (Anthropic, OpenAI or a compatible server). The gateway adapters follow the official SDK and API contracts but were exercised only through the fake provider.
- Model-quality evaluation scores (they need a configured model).
- Web research against a live search provider.
- SMTP delivery (development uses the console outbox).
- Automated browser tests. There are none yet; the browser check above was done by hand.

## Known limitations

- **Personal AI keys:** Gemini uses Google's OpenAI-compatible endpoint, and Groq, OpenRouter and Ollama use the OpenAI wire format. Only Anthropic models have built-in prices, so other providers' calls are metered for tokens but recorded at $0 cost, and workspace AI budgets don't limit them. Embeddings still use the server setting (`NEXUS_EMBEDDING_MODEL`), not personal keys. Provider adapters were tested with simulated responses, not against live accounts.

- **Connectors:** PostgreSQL, MySQL/MariaDB, SQL Server and MongoDB. Snowflake, BigQuery and others need new connector adapters (see ADR 007).
- **SQL Server read-only enforcement:** SQL Server has no read-only transaction mode. NexusAI validates every query (single SELECT, function deny-list, allow-lists), runs it in a transaction that is always rolled back, and warns at connection time if the login can modify data. A login with only `db_datareader` is strongly recommended.
- **MongoDB:** queries are aggregation pipelines over one collection (with `$lookup` to permitted collections). Fields are inferred from a sample of the 200 newest documents per collection, one level of nesting deep, so rare fields may be missed. Arrays and sub-documents are returned as JSON text.
- **Embeddings:** the default `hash` embedder is offline lexical feature hashing. Hybrid search works, but semantic recall is weaker than with a neural embedder. Configure `openai:` or `compat:` embeddings for better quality, then re-index.
- **Forecasting:** linear trend with an 80% prediction interval only. No seasonality.
- **Dashboard layout:** widgets are moved and resized with buttons on a 12-column grid. There is no drag and drop.
- **Billing:** plans, quotas and history are real, but no payment processor is integrated. Plan changes are recorded as not charged.
- **Tenancy hardening:** isolation is enforced in application code and tested. PostgreSQL row-level security as a second layer is not enabled yet.
- **Rate limiting:** in-process. With several API replicas, limits apply per replica. A shared store (Redis) would be needed for global limits.
- **Observability export:** a basic Prometheus endpoint exists (`/metrics`, off by default). There is no OpenTelemetry exporter. Latency figures are windowed gauges, not histograms, and counters reset on restart.
- **Worker logs:** the Logs tab reads an in-memory buffer of the API process (size `NEXUS_LOG_BUFFER_SIZE`, lost on restart). A separately run worker has its own buffer, so its lines are not in the Logs tab. Read them from the worker's output.
- **Failed sign-ins for unknown emails** are not audited, to keep the log from being flooded. Only failures for existing accounts and lockouts are.
- **Request ids:** runs and jobs created before migration 0005 have no request id, so Request lookup finds them only by their own id.
- **Connection checks** run only on demand ("Check now") and on schema refresh. There are no scheduled checks, so a source can look healthy while it is down.
- **Model error grouping:** model errors in the breakdown are grouped by the first 100 characters of the error text, so similar errors can appear as separate rows.
- **SQL policy rejection history** starts when migration 0005 was applied. Earlier blocked queries are not counted.
- **Scheduling:** cron is evaluated in UTC.
- **Feature switches:** switching off `personal_ai_keys` does not remove keys users already saved (they are still used). Existing data sources keep working when `data_connections` or a `connector.*` switch is turned off. With `approvals` off, emailing a report and activating an automation cannot be done. `demo_data` is platform-level only. There is no UI to grant platform admin; set `users.is_platform_admin` in the database.

### Known gaps found in review and deliberately left open
- **Proxy addresses:** client IPs come from the socket address. Behind a proxy not trusted via `--proxy-headers`, all users share one per-IP limit. The Docker image trusts forwarded headers from any address.
- **Stale-job double run:** a job locked for more than 15 minutes is re-queued and may run twice if it was only slow.
- **Quota race:** concurrent queued reports can pass the quota check together and exceed the limit slightly.
- **Fallback stream repeat:** when a fallback model takes over mid-stream, already streamed text can repeat.
- **Compressed uploads:** no protection against zip bombs in DOCX and XLSX beyond the upload size limit.
- **DNS rebinding:** personal Ollama addresses are resolved and checked when saved, not on every call.
- **Editing a source:** "Test connection" on the edit form does not use the stored password.
- **Retention:** the workspace retention period cannot be cleared after it is set.

## Deferred (Release 3)

- Knowledge graph over entities extracted from documents and schemas.
- Multimodal: OCR for scanned PDFs, image and chart understanding.
- Sandboxed Python analytics. Analytics are currently deterministic built-in functions, so no model-written code is executed.
- MCP and third-party integrations (Slack, Google Drive, CRM).
- SSO (SAML/OIDC) and SCIM provisioning.

## Acceptance criteria (summary)

| Criterion | How it is met |
|---|---|
| No fabricated results | Numbers come from executed SQL or code-computed statistics. Unsupported numbers are flagged, estimated figures in visuals are labelled, invalid citations stripped, and the agent abstains without evidence |
| Read-only analytical access | Policy gate + READ ONLY transaction + timeout + row limit; DELETE/UPDATE/DDL rejected (tested) |
| Org isolation | Server-side org resolution, `org_id` scoping, 404 on foreign ids (tested) |
| Credentials protected | Encrypted at rest, never returned, never in prompts or logs |
| No duplicate external actions | Idempotency keys + approval `executed_at` (tested) |
| Approvals gate external actions | Report email and automation activation require approval; rejected or expired requests never run; an edited report or changed automation is refused at execution (tested) |
| Administrators control which features are active | Platform and workspace switches, enforced in the API and reflected in the UI (tested) |
| Auditability | Append-only, hash-chained audit log with filters, change diffs, verification and CSV/JSON export (tested) |
| Failures can be traced | Request id on errors, runs, jobs, audit events and logs; run traces with a sanitised debug bundle; health checks with fix hints (tested) |
