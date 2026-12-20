# 6. Security, plans and limits

## Security controls
| Concern | Control |
|---|---|
| Data isolation between organizations | The workspace is resolved on the server, every query is filtered by it, and another org's items return "not found". |
| Writes to your databases | None. A single SELECT only, with function deny-lists, table/column allow-lists, a row limit, a READ ONLY transaction and a timeout. |
| Credential safety | Database passwords and AI keys are encrypted (Fernet), never returned, never in prompts, and redacted in logs. |
| Prompt injection | Documents and web pages are treated as untrusted data. Tool access is decided in code, not by the model. External actions need approval. |
| SSRF in web research | Blocks private, loopback and link-local addresses, with size and time limits. |
| Sessions | HttpOnly cookies, CSRF header, hashed tokens, login lockout after 8 failures, other sessions revoked on password change. |
| Retries | Idempotency keys stop duplicate jobs, usage, plan changes and sends. |
| History tampering | The audit table is append-only (database trigger) with a per-org hash chain. |
| Cost control | Plan quotas, a monthly budget and a per-run model-call limit. |

## Plans
| | Free | Team | Business |
|---|---|---|---|
| Price | $0 | $49/mo | $199/mo |
| Members | 3 | 15 | 100 |
| Data sources | 1 | 5 | 25 |
| Storage | 50 MB | 2 GB | 20 GB |
| AI requests/mo | 300 | 5,000 | 50,000 |
| Reports | 10 | 200 | 2,000 |
| Automations | 0 | 10 | 100 |
| Web research | 10 | 200 | 2,000 |
| AI budget/mo | $5 | $100 | $1,000 |

No payment processor is connected, so plan changes are recorded as not charged.

## Known limitations
- Only Anthropic models are priced. Other providers are metered for tokens at $0 cost.
- Provider adapters were tested with simulated responses, not live accounts.
- SQL Server has no read-only transaction mode. Use a `db_datareader` login.
- MongoDB fields are inferred from a sample of 200 documents per collection, one level deep.
- The default `hash` embedder has weaker semantic recall than a neural one.
- Forecasts are linear only, with no seasonality.
- Dashboard widgets use buttons, not drag and drop.
- No dark mode.
- Rate limits are per API process. Several replicas need a shared store.
- No Prometheus or OpenTelemetry exporter yet.
- Cron schedules run in UTC.
- Not yet built: knowledge graph, OCR, sandboxed Python analytics, Slack/Drive/CRM integrations, SSO and SCIM.

The full status is in the [roadmap](../roadmap.md).
