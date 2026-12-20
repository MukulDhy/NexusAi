# 10. Monitoring and troubleshooting

This chapter explains what the **Monitoring** page and the **Audit** page show, what each number means, and how to work out why something failed. For endpoint details see [07-api-reference.md](07-api-reference.md). For the related settings see [04-configuration.md](04-configuration.md).

## Who sees what
| Area | Who | Notes |
|---|---|---|
| Monitoring (Overview, Runs & traces, Jobs, Health, Request lookup) | Anyone with `audit.view` (owners and admins) | Scoped to the active workspace |
| Monitoring → Audit summary | Same, when the `audit_log` feature is on | |
| Monitoring → Evaluations | `ai.configure` and the `evaluations` feature | |
| Monitoring → Logs and Platform | Platform administrators only | Process-wide, not scoped to a workspace |
| `GET /metrics` (Prometheus) | Platform admin or a bearer token | Off unless `NEXUS_METRICS_ENABLED=true` |

Everything on these pages is made of counts, timings, costs, status values and safe error codes. Answers, query results, passwords and keys are never shown. Email addresses are masked in log lines and in the debug bundle.

## The Reference id
Every API response carries an `X-Request-ID` header. When something fails in the app, the red error box ends with **Reference: `<id>`**. That is the same id. It is stored on:

- the **run** (an AI answer),
- the **job** (background work such as indexing or a report),
- every **audit event** written during that request,
- every **log line** from the API process for that request.

So one id connects what the user saw to the trace, the job, the audit trail and the server log. A job started by a request keeps that request's id, and the worker uses it for its own log lines and audit events.

## The Monitoring tabs
Pick a time range at the top right (last hour, 6 hours, 24 hours, 7 days, 30 days or 90 days). **Auto-refresh** reloads the data every 15 seconds. Tabs and opened records are in the page address, so a link to a trace or a job can be shared and the browser's Back button works.

### Overview
| Section | What it tells you |
|---|---|
| AI runs | Chat answers started in the range, with how many failed or were cancelled |
| Failure rate | Failed runs divided by all runs. The tile turns amber above 3% and red above 10% |
| p50 / p95 latency | Half of the answers finished faster than p50. 95% finished faster than p95. Look at p95 for "feels slow" |
| p95 first token | How long the slowest 5% waited before the first word appeared |
| AI cost, tokens in / out | Money and tokens spent. Tokens in are what you sent to the model, out are what it wrote. Thumbs up and down counts are shown under it |
| Trend charts | Runs and failures, p95 latency, cost and tokens over time. Hourly buckets for ranges up to 48 hours, daily otherwise |
| Usage vs plan limits | How much of each plan quota is used, with the plan name. (The summary tiles show only quotas at 50% or more.) |
| Errors by code and tool | What failed and why, grouped (see [error codes](#error-codes)) |
| SQL policy rejections | Queries the safety checks blocked, grouped by rule. "AI-generated" are blocked attempts inside answers, "manual" are blocked queries typed into the query runner |
| Latency by tool and by intent | p50 and p95 per tool (sql, docs, web) and per kind of question, with failures and retries |
| Cost by model, provider and user | Where the money goes. The user list shows the 10 biggest |
| Slowest and most expensive runs | Click through to the trace |
| Operations | Jobs queued and running, failed jobs, stale locks, pending approvals, automation success rate, documents indexed or failed |
| Data connections | Health, last latency and 24-hour failures per source |
| Sign-in activity | Sign-ins, failed sign-ins, lockouts for members of this workspace (needs the audit log feature) |

**Stale lock** means a job has been *running* for more than 15 minutes. The worker re-queues such jobs, so a stale lock usually means a worker died or a handler is stuck.

### Runs & traces
A table of AI runs. Filter by status, intent, user email, a request or run id, and minimum latency, and sort by most recent, slowest or most expensive. Click a row to open the **trace**:

- The header shows status, kind and intent, latency and first-token time, cost, tokens, the user, the start time, the request id and the run id.
- The **timeline** lists, in order, every tool call (SQL, document search, web search) and every model call, with the offset from the start, duration, status, error code, retries and, for SQL, the query text with a copy button. Model calls show provider, model, prompt version, tokens and cost.
- **Related to this request** lists other runs, jobs and audit events with the same request id.
- **Copy debug bundle** puts a sanitised JSON on your clipboard that you can paste into a ticket (see [below](#the-debug-bundle)).

### Jobs
Background jobs of the workspace (indexing, reports, dashboards, automations, evaluations, schema sync). Filter by status and kind. A red **stale lock** badge marks a stuck job. Open a job to see its **attempt history**: one line per attempt with the worker, start and end time, the outcome (succeeded, will retry, failed, interrupted, cancelled) and the error. The job's request id links to **Request lookup**. Owners and admins see all jobs. Other members see only their own, on the Jobs page.

### Health
Two parts:

1. **System health**: eight checks (nine for platform admins) described in the [health checks table](#health-checks).
2. **Data connection health**: one row per data source with its status, the last check time, latency and checks/failures in the last 24 hours. **Check now** runs a connection test and records it. **History** lists past checks with result, latency, source (`manual` or `sync`) and the safe error message. The last 200 checks per source are kept.

Connection checks happen when someone presses **Check now** (or the check button on a source) and when a schema is refreshed. They do not run on a schedule, so a source that nobody touches can show "ok" while it is down.

### Request lookup
Paste a request id (the "Reference" from an error), or a run id or job id. You get the runs, jobs and audit events that request caused, each linking to its trace, job or audit entry. Platform admins also see the matching server log lines, and a list of records in other workspaces. An id that belongs to another workspace shows nothing (see [limits](#limits-and-caveats)).

### Audit summary
A digest of the audit log for 1, 7, 30 or 90 days: events per day with denied and failed counts, top actors and actions, the sensitive actions that happened and the latest of them, and sign-in numbers. "Open in audit log" jumps to the filtered list. The same view is on the Audit page under **Activity summary**.

### Logs (platform admins)
Recent log lines of the API process, newest first. Filter by minimum level, text, request id and logger prefix (for example `nexus.jobs`). A traceback can be expanded and copied. Click a request id in a line to filter on it. See [log buffer caveats](#log-buffer-caveats).

### Evaluations
Starts the quality test suites and lists past results. See the user guide.

### Platform (platform admins)
Process-wide health: uptime and request counts, request p50/p95 and 5xx rate, database connection pool use, the job queue across all workspaces, worker heartbeats, sign-in failures and lockouts in 24 hours, latency per route group, log buffer fill, and one row per workspace for the last 30 days.

## Error codes
These appear in **Errors by code and tool** and in a trace.

| Code | Source | Meaning | What to do |
|---|---|---|---|
| `no_schema` | sql tool | The data source has no schema snapshot yet | Refresh the source's metadata |
| `unanswerable` | sql tool | The model decided the data cannot answer the question | Check the question and the glossary notes, or that the right tables are included |
| `policy_violation` | sql tool | The generated query was blocked by the safety rules | Normally harmless (the agent retries). If it keeps happening, see **SQL policy rejections** for the rule |
| `query_error` | sql tool | The database rejected the query (bad column, syntax, timeout) | Open the trace and copy the query. Check the table is included and allowed |
| `connector_error` | sql tool | The database could not be reached or refused the login | See [a failing connection](#a-failing-data-connection) |
| `model_error` | sql tool | The AI provider call failed | See [a failed answer](#a-failed-answer) |
| `internal_error` | sql tool | An unexpected error inside NexusAI | Look up the request id in Logs |
| `search_error` | web tool | The web search provider failed | Check the search provider settings |
| `unknown_error` | sql tool | A failure with no recorded code | Use the trace and logs |
| `job_failed` | job | A job ended in failed | Open the job's attempt history |
| `run_failed` | run | A run ended in failed | Open the trace |

Model errors are grouped by the first 100 characters of the provider's error text, so two errors that differ later in the text can appear as separate rows. Runs, jobs and tool calls from before the observability update have no code and no request id.

## How to debug
### A failed answer
1. Ask the user for the **Reference** in the red error box, or find the run: **Monitoring → Runs & traces**, filter by user and status *failed*.
2. Open the trace. The first step marked failed (red) in the timeline is usually the cause. Read its error code from the table above.
3. For `connector_error`, test the source (Health tab). For `model_error`, check the AI provider and the user's key (Settings → AI keys), and the **Cost by model** table for an error count on that model. For `query_error`, copy the SQL and run it in the database tool of your choice.
4. If the cause is not visible, platform admins can open **Logs** and filter by the request id for the full traceback.
5. To hand the case to someone else, copy the debug bundle.

### A slow answer
1. **Overview → Latency by tool** shows whether SQL, document search or web search is slow, and **Latency by intent** whether one kind of question is slow.
2. **Slowest runs** or the sort option *Slowest* in Runs & traces finds individual cases. A high first-token time with a normal total means the model was slow to start. A long `sql` tool duration means a slow database query, so look at the query in the trace, at indexes and at the row limit.
3. High retries on the `sql` tool mean the model's first queries failed and were repaired. That costs time and money. Add glossary notes or narrow the allowed tables.
4. Platform admins: **Platform → Request latency by route group** shows whether the API as a whole is slow, and the pool tile shows whether database connections are exhausted.

### A failed job
1. **Monitoring → Jobs**, filter by status *failed*. Open the job.
2. Read the **attempt history**. `interrupted` means a worker stopped responding (see stale locks). `retry` means the job failed with a temporary error and was scheduled again with a growing delay. The last line shows the final error.
3. Check the **Health** tab: is a worker alive? Is the queue growing?
4. Fix the cause, then press **Retry**. A manual retry resets the attempt counter and is recorded in the history.
5. Use **Everything tied to this request** to see the audit events and, for platform admins, log lines.

### A failing data connection
1. **Monitoring → Health → Data connection health**. Press **Check now** and read the message. Open **History** to see whether it fails always or sometimes, and how the latency moves.
2. Match the message with the table in [chapter 9](09-connecting-databases.md#troubleshooting).
3. Remember that the connection is made from the API server. A source that works in your desktop database tool can still fail here.

### Slow queries
Open the run's trace and look at the `sql` tool event: duration, row count, attempts and the query text. The per-query timeout is `NEXUS_SQL_STATEMENT_TIMEOUT_MS` (default 15 seconds) and the row cap `NEXUS_SQL_MAX_ROWS`. A source whose **last latency** is high on the Health tab is slow to answer even a trivial check.

### Something that "should not have happened"
Use the audit log: filter by actor, action or a request id, open the event and read **What changed** (before and after values). Press **Verify now** to check the log has not been altered.

## The debug bundle
**Copy debug bundle** (in a run trace) copies JSON with schema `nexusai.debug-bundle/1`. It contains:

- run status, kind, intent, error, request id, latency, tokens and cost,
- the plan and the status and duration of each step,
- for each tool and model call: timings, status, error code, retries, tokens, cost and model names, and the SQL text,
- the audit actions and jobs tied to the same request.

It leaves out the question text, the answer, result rows, user email addresses and anything that looks like a secret (keys named password, token and similar are replaced by `[REDACTED]`, and connection strings and bearer tokens are masked). Question and query lengths are included instead of their text. SQL text is included, so read it once if your queries can contain personal values before you share the bundle outside your company.

## Health checks
Shown on **Monitoring → Health**. Each check is *pass*, *warn* or *fail*, with a message and a **How to fix** hint when it is not passing. The overall status is the worst of them.

| Check | Fails or warns when | Fix |
|---|---|---|
| Database | Fail: the app database is unreachable. Warn: a trivial query takes over 250 ms | Check `NEXUS_DATABASE_URL`, that PostgreSQL is running, load and network latency |
| Database migrations | Fail: the database is behind the code (or has no version). Warn: the migration scripts cannot be read | Run `alembic upgrade head` from `backend/`, then restart the API and worker |
| Background worker | Warn: no heartbeat in the last minute, or a worker is alive but the oldest queued job has waited over 5 minutes. Fail: no heartbeat and a job has waited over 2 minutes | Start a worker (`python -m app.worker`) or set `NEXUS_RUN_WORKER_IN_PROCESS=true`. If the queue is saturated or a job is stuck, check Jobs and the logs |
| File storage | Fail: the storage directory is not writable. Warn: less than 1 GB or 5% free | Create the directory with write access (`NEXUS_STORAGE_DIR`) or free space |
| AI provider | Warn: no platform provider configured (users with personal keys can still ask questions) | Set `NEXUS_ANTHROPIC_API_KEY`, `NEXUS_OPENAI_API_KEY` or `NEXUS_COMPAT_BASE_URL` with the model settings, or have users add keys |
| Web search provider | Warn: none set. Fail: a provider is set but its key or address is missing | Set `NEXUS_SEARCH_PROVIDER` and the matching key or URL. Optional |
| Email delivery | Fail: SMTP selected without a host. Warn: emails failed in 24 hours or are pending over 10 minutes, or (production) the mailer is `console` | Set `NEXUS_MAILER=smtp` and the SMTP settings. Check the worker runs |
| Feature config file | Warn: file missing or has unknown or non-true/false entries. Fail: invalid JSON or not an object | Fix `config/features.json` ([chapter 8](08-admin-console-and-feature-switches.md)) |
| Security configuration (platform admins only) | Warn (fail in production): development secret key, insecure cookies in production, or `/metrics` enabled without a token | Set a unique `NEXUS_SECRET_KEY` (32+ characters), `NEXUS_COOKIE_SECURE=true`, and a metrics token |

Messages never contain secrets or connection strings. File system paths are shown to platform admins only.

## Audit log
Under **Audit** (needs the `audit_log` feature and `audit.view`). Events are always recorded, even when the viewer is switched off.

- **Filters:** free-text search, action (starts with, with suggestions), actor email, resource type, outcome (success, failure, denied), since and until, request id, and **Sensitive only**. Quick presets cover sensitive actions, denied or failed, sign-ins, access changes, AI key changes, data source changes, exports and deletions. **Save** keeps the current filter in your browser under a name you choose. Filters are in the address, so a filtered view can be linked.
- **Event details:** actor, time, address, request id (copy, or filter by it), the resource with a link where one exists, the chain hash, **What changed** (before and after values), the full details, links to the related run or job trace, and the other events of the same request.
- **Sensitive actions:** member and role changes, AI key changes, feature and workspace setting changes, plan changes, data source changes, deletions, exports, password changes and resets, "sign out everywhere", and rejected queries. They carry an amber badge.
- **Activity summary:** the digest described under [Audit summary](#audit-summary).
- **Verify now** re-checks the hash chain and records when it ran and what it found, shown as a badge next to the log. A broken chain names the first bad event. `GET /v1/audit/verify` checks without recording.
- **Export** downloads CSV or JSON of the current filter (up to 50,000 rows, needs the `exports` feature). The export itself is written to the audit log. CSV cells that start with `= + - @` are prefixed so spreadsheets do not run them. JSON includes the chain hashes.
- Failed sign-ins for a known account and lockouts are recorded (`auth.login` denied, `auth.account_locked`).

## Prometheus metrics
Optional, off by default. Set:

```
NEXUS_METRICS_ENABLED=true
NEXUS_METRICS_TOKEN=<a long random string>
```

With metrics off, `GET /metrics` returns 404. With them on, send `Authorization: Bearer <token>`, or sign in as a platform administrator. Without a token configured only a platform admin session works, and the Health tab warns you.

The endpoint is at the API root (not under `/v1`). In the Docker full stack the web container does not forward `/metrics`, so scrape the API directly on port 8000.

Prometheus scrape example:

```yaml
scrape_configs:
  - job_name: nexusai
    metrics_path: /metrics
    scrape_interval: 30s
    authorization:
      type: Bearer
      credentials: <the value of NEXUS_METRICS_TOKEN>
    static_configs:
      - targets: ["api.internal.example.com:8000"]
```

Quick check from a shell: `curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/metrics`.

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `nexus_uptime_seconds` | gauge | | Seconds since the API process started |
| `nexus_http_requests_total` | counter | `group`, `status_class` | Requests since start, by route group (such as `/v1/chat`) and `2xx`/`3xx`/`4xx`/`5xx` |
| `nexus_http_request_duration_ms` | gauge | `group`, `quantile` (0.5, 0.95) | Latency over the most recent 500 requests of that group |
| `nexus_db_pool_connections` | gauge | `state` (size, checked_out, overflow, checked_in) | Database connection pool use |
| `nexus_jobs` | gauge | `state` (queued, running, stale_locks) | Jobs across all workspaces |
| `nexus_job_oldest_queued_age_seconds` | gauge | | Age of the oldest job that is ready to run |
| `nexus_workers_alive` | gauge | | Workers with a heartbeat in the last minute |
| `nexus_log_records_total` | counter | `level` | Log lines since start, by level |

Counters and the request window live in the API process and reset when it restarts. With several API replicas, scrape each one. The latency values are gauges over a window, so they are not Prometheus histograms.

Useful alerts: `nexus_workers_alive == 0`, `nexus_jobs{state="stale_locks"} > 0`, a rising `nexus_job_oldest_queued_age_seconds`, a growing `nexus_http_requests_total{status_class="5xx"}`, and `nexus_db_pool_connections{state="checked_out"}` close to `size` plus overflow.

## Log buffer caveats
- The **Logs** tab reads an in-memory buffer of the **API process**. It holds the latest `NEXUS_LOG_BUFFER_SIZE` lines (default 2000, from 100 to 50,000) of level INFO and above. Older lines are dropped, and the buffer is empty after a restart.
- A **separately run worker** (`python -m app.worker`, or the Docker `worker` container) keeps its own buffer that the Logs tab cannot see. Read its output from the process or container logs (`docker compose logs worker`). With `NEXUS_RUN_WORKER_IN_PROCESS=true` the worker thread shares the API's buffer. The worker's audit events and job history still carry the request id.
- With several API replicas, the tab shows the replica that served your request.
- Lines are redacted before they are stored (secrets, connection strings, bearer tokens, email addresses). The same JSON lines go to standard output, where your log platform can keep them for longer. That is the place for history and for alerting on log content.

## Limits and caveats
- Runs and jobs created before the observability update have no request id. Request lookup says so when you search by their run or job id.
- A failed sign-in with an email address that has no account is not written to the audit log (it would let anyone fill the log). Failures for existing accounts are.
- The SQL policy rejection history starts when the update was installed. Earlier blocked queries are not counted.
- Connection checks are not scheduled.
- A request id lookup shows only the active workspace. Platform admins can search all workspaces.
