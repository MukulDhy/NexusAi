# 2. What NexusAI can do

## Ask your data and documents (Chat)
- Ask in plain language. A planner splits the question into steps and picks the right tools: SQL (or Mongo pipeline), document search, web research, or a mix.
- Answers stream live and show the steps taken, the SQL or pipeline that ran, charts, document citations and the assumptions made.
- **Every query is checked before it runs, on every database**: cancelled or failed records counted as sales, joins that contradict the foreign keys, joins that count rows twice, products split into variants or merged by name, and a last day that is cut off. The model has to correct what is found. Join checks need foreign keys in the database, so they do not apply to MongoDB.
- Totals and time spans are calculated by the system, not by the model, and the filters named in an answer are read from the query itself.
- Citations are checked. References to evidence that doesn't exist are removed, and numbers that don't appear in any evidence are flagged.
- It shows how it read your question (goal, metric, period, filters). If you gave no period and time matters, it uses this year to date and says so. **Adjust** changes the period, split or filters.
- **Visuals on request:** charts, flowcharts and other diagrams, tables, timelines, checklists and forms. Charts of your data use the real query rows; figures the AI estimated are labelled.
- **Save to dashboard** under a chart or query result turns it into a dashboard widget.
- Questions that build on each other ("find the weakest region, then list its products") run in order, and the second uses the real result of the first.
- General requests (explanations, writing, a diagram of a process) are answered too, without using company data.
- Statistics (summary, trend, anomaly detection, linear forecast with an 80% interval) are computed by code, not by the model.
- Follow-up questions keep context. You can pin specific sources, edit a question, regenerate, or cancel a run.
- Suggested questions (off by default): admins can switch them on in Settings → AI & research. They use one extra AI call per answer.
- If a question needs data you haven't added, it names what is missing instead of answering something else. If only part is missing, it answers the rest. Read-only questions are never refused as "out of scope"; only destructive or secret-seeking requests are refused.
- Destructive or secret-seeking requests (delete, drop, passwords, API keys) are refused.

## Connect data sources
- **PostgreSQL, MySQL/MariaDB, SQL Server, MongoDB**, including cloud databases (for example Atlas `mongodb+srv`).
- A step-by-step wizard tests the connection, lists the schemas (or databases) and lets **you choose which are included**. Only those are shown to the AI and queryable. You can change the choice later under Source → Access.
- The schema is discovered automatically and versioned, with a diff when it changes.
- Per-source access: choose which roles may use a source, and allow-list tables and columns. Shared dashboards respect this per viewer.
- A business glossary (metrics, tables, columns) teaches the AI your terminology.
- Passwords are encrypted at rest and never returned.

## Documents (knowledge base)
- Upload PDF, DOCX, Markdown, TXT, CSV and XLSX files, such as policies, contracts and reports.
- Files are parsed, chunked, embedded and indexed in the background, with retry and cancel.
- Hybrid search (vector plus full-text) with role-based access filtering. Weak results trigger one corrective re-search.
- Replacing a document creates a new version. Older versions stay in history but are left out of search.

## Web research (optional)
- Uses Tavily, Brave or SearXNG, and must be switched on per workspace.
- If you choose web research as the only source, the first question always searches the web instead of answering from the AI's general knowledge.
- Only a short search query leaves your system. Fetched pages are treated as untrusted data and SSRF-protected.

## Dashboards
- Save any query result or data chart from a chat answer to a dashboard.
- Build dashboards from validated SQL widgets (KPI cards, line, area, bar, pie, scatter, funnel, heatmap, histogram).
- A date range filter applies across widgets. Widgets can be moved and resized on a 12-column grid.
- "Generate" lets the AI propose widgets and keeps only those whose SQL runs.

## Reports
- Generate a structured report with an executive summary, sections, charts and citations.
- Export to Markdown, HTML or DOCX.
- Emailing a report requires approval. The approved version is the one sent: if the report changes first, the send is refused.

## Automations
- Scheduled reports and metric alerts on a cron schedule (minimum interval 1 hour, evaluated in UTC).
- Each occurrence runs exactly once. Activating an automation requires approval. Editing it while it waits withdraws the request.

## Approvals
- Pending external actions show their destination, details and risks, and expire automatically.
- Only owners and admins decide. Rejected, expired or cancelled approvals never run.

## Admin console and feature switches
- Platform admins and workspace owners/admins choose which features are active. Switched-off features disappear from the app and return `feature_disabled` from the API.
- Two levels: **platform** (a config file plus overrides in the console, applies to every workspace) and **workspace**. A feature is active only when both allow it.
- 20 switches cover chat, documents, web research, dashboards, reports, exports, automations, approvals, evaluations, data connections (and each database engine), demo data, audit log viewer, team invitations, billing, developer panel and personal AI keys. See [chapter 8](08-admin-console-and-feature-switches.md).

## Developer panel
- Owners and admins press **Developer** in the top bar to see what happened behind their own answers: prompts, model replies, SQL, result rows, timings, API calls and log lines.
- It stores more data with each answer while it is on. See the caveats in [chapter 8](08-admin-console-and-feature-switches.md#caveats).

## Personal AI keys
- Each user adds Claude, OpenAI, Gemini, Groq, OpenRouter or Ollama keys under **Settings → AI keys**.
- "Check key & load models" validates the key and lists available models. Pick a fast model and a smart model.
- A key belongs only to the user who added it and is used for their requests in any workspace.
- Custom Ollama addresses must be http(s) and can't point at link-local (cloud metadata) addresses. Operators can turn custom addresses off.
- Optional server-wide fallback model through `.env`.

## Team and administration
- Roles: owner, admin, analyst, viewer. Invite members by email link and manage roles.
- Workspaces: a user can belong to several, and the active one is chosen per session.
- **Monitoring:** one page with tabs: Overview (failure rate, p50/p95 latency, cost, tokens, trends, errors by code, SQL policy rejections, latency and cost by tool, intent, model and user, quota use, queue, approvals, documents, connection health, sign-in activity), Runs & traces (filters, a step-by-step timeline of tool and model calls, and a sanitised **debug bundle** to copy), Jobs (with attempt history and stale-lock warnings), Health (system checks with fix hints, and a recorded history of each data source's connection checks), Request lookup, Audit summary and Evaluations. Platform admins also get Logs and Platform. See [chapter 10](10-monitoring-and-troubleshooting.md).
- **Request ids:** every error shows a **Reference**. Paste it into Monitoring → Request lookup to find the run, job and audit events it caused.
- **Audit log:** append-only and hash-chained. Filter by text, action, actor, resource, outcome, dates, request id or sensitive actions, save filters, open an event to see what changed (before and after), view an activity summary, **verify** the chain (the result is remembered and shown as a badge), and export CSV or JSON. Exports include executed SQL and are safe to open in a spreadsheet.
- **Jobs:** background work (indexing, reports, dashboards, automations, schema sync, evaluations). Admins see all jobs, other members see their own. A job shows its attempts, workers and errors, and is flagged when its lock is stale.
- **Prometheus metrics (optional):** `GET /metrics`, off by default, protected by a token or a platform-admin session.
- **Billing:** Free, Team and Business plans with quotas and a monthly AI budget. Plan changes are recorded, but no payment processor is connected.
- **Evaluations:** versioned test suites for SQL accuracy, retrieval, cited answers and routing.
- **Notifications** and a **dev mailbox** for emails in development.

## Demo data
A fictional company, "Kestrel Commerce": 2,400 customers, 47 products, about 27.5k orders, plus 7 policy documents. It has planted patterns to investigate, such as an Electronics revenue drop, high headphone returns and an under-performing sale.
