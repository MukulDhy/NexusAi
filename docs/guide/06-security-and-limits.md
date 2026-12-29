# 6. Security, plans and limits

## Security controls
| Concern | Control |
|---|---|
| Data isolation between organizations | The workspace is resolved on the server, every query is filtered by it, and another org's items return "not found". Evaluation runs are scoped to their workspace too |
| Writes to your databases | None. A single SELECT only, with function deny-lists, table/column allow-lists, a row limit, a READ ONLY transaction and a timeout |
| Restricted tables and columns | The SQL policy resolves CTE names properly (a CTE that reads a restricted table is still checked) and rejects whole-row references such as `to_jsonb(t)` or `t::text` that would return columns outside the allow-list |
| Credential safety | Database passwords and AI keys are encrypted (Fernet), never returned, never in prompts, and redacted in logs. Connection errors shown to users are generic, so driver text can't leak connection details |
| Prompt injection | Documents and web pages are treated as untrusted data. Tool access is decided in code, not by the model. External actions need approval |
| Approval integrity | An emailed report is sent only if its content is unchanged since approval (SHA-256 check). An automation activates only if it is still pending that same approval. Editing a pending automation withdraws the request |
| Shared dashboards | Widget results are filtered per viewer. Someone without access to a widget's data source sees no SQL or data for it, and exports leave it out |
| SSRF in web research | Blocks private, loopback and link-local addresses, with size and time limits |
| Model server addresses | A personal Ollama address must be http(s) without embedded credentials, and link-local or unspecified addresses (cloud metadata) are rejected. Operators can disable custom addresses entirely (`NEXUS_AI_ALLOW_CUSTOM_BASE_URLS=false`) |
| Sessions | HttpOnly cookies, CSRF header, hashed tokens, login lockout after 8 failures, other sessions revoked on password change. Sign-in redirects only to same-site paths |
| Brute force and abuse | Per-user rate limit, plus a per-IP limit on register, login, forgot and reset (`NEXUS_AUTH_RATE_LIMIT_PER_MINUTE`, default 20) |
| Jobs | Owners and admins see all jobs of a workspace. Other members see and manage only their own |
| Exports | Audit CSV cells that begin with `=`, `+`, `-` or `@` are neutralised so spreadsheets don't run them |
| Retries | Idempotency keys stop duplicate jobs, usage, plan changes and sends |
| History tampering | The audit table is append-only (database trigger) with a per-org hash chain |
| Cost control | Plan quotas, a monthly budget, a per-run model-call limit and 8,000 output tokens per model call |
| Developer panel | Prompts and result rows are recorded only for people who may configure AI, shown only for their own answers, and deleted with the conversation |
| Generated visuals | The model returns data for known block types, never code or markup. The server validates it, and figures the AI estimated are labelled |
| Switching features off | Administrators can turn features off for the platform or a workspace ([chapter 8](08-admin-console-and-feature-switches.md)). Audit events are always recorded |

## Plans
| | Free | Team | Business |
|---|---|---|---|
| Price | $0 | $49/mo | $199/mo |
| Members | 3 | 15 | 100 |
| Data sources | 10 | 25 | 100 |
| Storage | 50 MB | 2 GB | 20 GB |
| AI requests/mo | 300 | 5,000 | 50,000 |
| Reports | 10 | 200 | 2,000 |
| Automations | 0 | 10 | 100 |
| Web research | 10 | 200 | 2,000 |
| AI budget/mo | $5 | $100 | $1,000 |

No payment processor is connected, so plan changes are recorded as not charged.

## Known limitations
**Product**
- Only Anthropic models are priced. Other providers are metered for tokens at $0 cost.
- Provider adapters were tested with simulated responses, not live accounts.
- SQL Server has no read-only transaction mode. Use a `db_datareader` login.
- MongoDB fields are inferred from a sample of 200 documents per collection, one level deep.
- The default `hash` embedder has weaker semantic recall than a neural one. Embeddings ignore personal keys.
- Forecasts are linear only, with no seasonality.
- Dashboard widgets use buttons, not drag and drop.
- No payment processor. Plan changes are recorded as not charged.
- Prometheus metrics are optional and basic (see [chapter 10](10-monitoring-and-troubleshooting.md#prometheus-metrics)). There is no OpenTelemetry exporter.
- The Logs tab shows only the API process's recent lines (in memory). A separately run worker's lines are not in it.
- Failed sign-ins with an email that has no account are not audited. Connection health is checked only on demand or when a schema is refreshed, not on a schedule.
- Runs and jobs created before request ids were stored cannot be found by request id.
- Cron schedules run in UTC.
- Not yet built: knowledge graph, OCR, sandboxed Python analytics, Slack/Drive/CRM integrations, SSO and SCIM.

**Known gaps in the safeguards** (reviewed, not yet fixed)
- **Proxy addresses:** the per-IP limit and session IP use the address the server sees. Behind a reverse proxy that isn't trusted through `--proxy-headers`, every user looks like the proxy and shares one limit. The Docker image trusts forwarded headers from any address, so don't publish the API port directly to the internet.
- **Rate limits** are in memory, per API process. Several replicas need a shared store.
- **Stale jobs:** a job locked for more than 15 minutes is treated as crashed and re-queued. A job that legitimately runs longer can run twice.
- **Quota race:** several queued reports can pass the quota check at the same time and exceed the monthly limit by a few.
- **Model fallback:** if a model fails part-way through a streamed answer and a fallback model takes over, the text already streamed can repeat.
- **Compressed uploads:** DOCX and XLSX files are zip archives. A deliberately crafted "zip bomb" is not detected beyond the upload size limit.
- **Model server addresses:** a personal Ollama address is checked when saved. A hostname that later resolves to a different address (DNS rebinding) is not caught.
- **Editing a source:** Test connection on the edit form doesn't use the stored password. Retype it to test. Listing schemas and saving do use the stored one.
- **Retention:** the workspace data-retention period can be changed (7 to 3650 days) but not cleared once set.
- **Feature switches:** switching off `personal_ai_keys` doesn't remove keys users already saved. See [chapter 8](08-admin-console-and-feature-switches.md#caveats).

The full status is in the [roadmap](../roadmap.md).
