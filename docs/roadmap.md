# NexusAI roadmap and status

This page tracks the phased plan, what is implemented and verified, and what is deliberately incomplete. It is kept honest: anything not listed as verified has not been exercised end to end.

## Phases

| Phase | Scope | Status |
|---|---|---|
| R1: Foundation | Auth, workspaces, RBAC, tenancy isolation, PostgreSQL connections with schema discovery, NL→SQL with safety controls, chat with streaming, cancel, edit, regenerate and feedback, document RAG with citations, audit log, quotas | Implemented |
| Beta | Agent orchestration with planning and corrective retrieval, multi-source synthesis, deterministic analytics and forecasting, charts, dashboards, reports with export, automations, approvals, web research, model gateway management, background jobs, admin monitoring, evaluations | Implemented |
| R3 | Knowledge graph, multimodal (OCR and image understanding), analytics code sandbox, MCP/external integrations | Deferred (see below) |

## Verification performed

- **Backend test suite:** 61 tests passing against PostgreSQL with a deterministic fake model. They cover auth flows, tenant isolation, SQL policy, document ingestion and versioning, chat orchestration (including abstention, refusal, bounded repair and multi-source answers), approvals, automation exactly-once scheduling, dashboards, reports, billing idempotency and audit immutability.
- **Frontend:** `tsc` typecheck and production build pass.
- **End-to-end smoke test** through the dev proxy, without a model provider: register, then create a workspace with demo data. Schema discovery runs (10 tables), a manual query executes and a DELETE is rejected. Seven documents are indexed. Chat streams cited passages in no-model mode. A dashboard widget is built from SQL and the layout is saved. Audit chain verification and the billing and admin endpoints all respond.
- **Docker:** `docker compose --profile full up` builds and starts db, api, worker and web. The same smoke test passes through nginx on :8080, with migrations applied by the API container and documents indexed by the separate worker container.

## Not yet verified

- Answers from a live LLM provider (Anthropic, OpenAI or a compatible server). The gateway adapters follow the official SDK and API contracts but were exercised only through the fake provider.
- Model-quality evaluation scores (they need a configured model).
- Web research against a live search provider.
- SMTP delivery (development uses the console outbox).
- Browser-level UI testing. Pages were built against the API contracts and typechecked, but no automated browser tests exist yet.

## Known limitations

- **Personal AI keys:** Gemini uses Google's OpenAI-compatible endpoint and OpenRouter and Ollama use the OpenAI wire format. Only Anthropic models have built-in prices, so other providers' calls are metered for tokens but recorded at $0 cost, and workspace AI budgets don't limit them. Embeddings still use the server setting (`NEXUS_EMBEDDING_MODEL`), not personal keys. Provider adapters were tested with simulated responses, not against live accounts.

- **Connectors:** PostgreSQL, MySQL/MariaDB, SQL Server and MongoDB. Snowflake, BigQuery and others need new connector adapters (see ADR 007).
- **SQL Server read-only enforcement:** SQL Server has no read-only transaction mode. NexusAI validates every query (single SELECT, function deny-list, allow-lists), runs it in a transaction that is always rolled back, and warns at connection time if the login can modify data. A login with only `db_datareader` is strongly recommended.
- **MongoDB:** queries are aggregation pipelines over one collection (with `$lookup` to permitted collections). Fields are inferred from a sample of the 200 newest documents per collection, one level of nesting deep, so rare fields may be missed. Arrays and sub-documents are returned as JSON text.
- **Embeddings:** the default `hash` embedder is offline lexical feature hashing. Hybrid search works, but semantic recall is weaker than with a neural embedder. Configure `openai:` or `compat:` embeddings for better quality, then re-index.
- **Forecasting:** linear trend with an 80% prediction interval only. No seasonality.
- **Dashboard layout:** widgets are moved and resized with buttons on a 12-column grid. There is no drag and drop.
- **Billing:** plans, quotas and history are real, but no payment processor is integrated. Plan changes are recorded as not charged.
- **Dark mode:** not implemented. The chart palette is validated for light surfaces only.
- **Tenancy hardening:** isolation is enforced in application code and tested. PostgreSQL row-level security as a second layer is not enabled yet.
- **Rate limiting:** in-process. With several API replicas, limits apply per replica. A shared store (Redis) would be needed for global limits.
- **Observability export:** metrics are visible in-app. There is no Prometheus or OpenTelemetry exporter yet.
- **Scheduling:** cron is evaluated in UTC.

## Deferred (Release 3)

- Knowledge graph over entities extracted from documents and schemas.
- Multimodal: OCR for scanned PDFs, image and chart understanding.
- Sandboxed Python analytics. Analytics are currently deterministic built-in functions, so no model-written code is executed.
- MCP and third-party integrations (Slack, Google Drive, CRM).
- SSO (SAML/OIDC) and SCIM provisioning.

## Acceptance criteria (summary)

| Criterion | How it is met |
|---|---|
| No fabricated results | Numbers come from executed SQL or code-computed statistics. Unsupported numbers are flagged, invalid citations stripped, and the agent abstains without evidence |
| Read-only analytical access | Policy gate + READ ONLY transaction + timeout + row limit; DELETE/UPDATE/DDL rejected (tested) |
| Org isolation | Server-side org resolution, `org_id` scoping, 404 on foreign ids (tested) |
| Credentials protected | Encrypted at rest, never returned, never in prompts or logs |
| No duplicate external actions | Idempotency keys + approval `executed_at` (tested) |
| Approvals gate external actions | Report email and automation activation require approval; rejected or expired requests never run (tested) |
| Auditability | Append-only, hash-chained audit log with verification and CSV export (tested) |
