# 5. User guide

## First run
1. Open the landing page and choose **Get started free**. **Create an account** and verify your email (in development, open Settings → Dev mailbox). After you sign in you go straight to the app, or back to the page you were trying to reach.
2. The **setup wizard** has five steps: **Workspace → Your AI key → Connect data → Upload documents → Start asking**. You can skip steps and finish them later. Steps for features an administrator has switched off don't appear.
3. Tick **Include demo data** to try the product immediately.

## Connect a database
1. **Sources → Add source** and choose the type.
2. Enter the connection details, then press **Test connection**. Fix any error shown.
3. Press **Next** to list the schemas or databases, then tick the ones the AI may use.
4. Save. NexusAI reads the structure and builds a versioned snapshot.
5. Later, change the included schemas, role access and allowed tables/columns in the source's **Access** tab.
6. Add glossary notes ("active customer = ordered in the last 90 days") so answers follow your definitions.

## Upload documents
**Documents → Upload** (owners and admins). Wait for the status to become *indexed*. Use *Replace* for a new version. Set which roles may see each file.

## Ask questions
- Open **Chat** and type a question. Pin sources if you want to limit where it looks.
- Check the line above the answer that says how your question was read. Press **Adjust** to change the period, split or filters.
- Ask for a visual if you want one: *"Show products per category as a pie chart"*, *"Draw a flowchart of our return process"*.
- Open the steps, SQL and citations to check how the answer was built.
- Good questions are specific: *"Compare return rates by product category for Q3 2026 and explain the highest one using the refund policy."*
- Stop a run, edit a question, or regenerate an answer if needed.

## Build a dashboard
The quickest way: ask a question in chat and press **Save to dashboard** under the chart or query result. Pick a dashboard or name a new one. The widget keeps the query, so **Refresh** shows current data.

Or start from **Dashboards → New.** Add widgets with SQL, or choose **Generate**. Set the date range, then arrange the widgets.

## Create a report
**Reports → New**, describe what you need, wait for the job to finish, review it, and export (MD, HTML or DOCX). Emailing needs approval.

## Automate
**Automations → New.** Choose a scheduled report or a metric alert, set the schedule, and submit. An owner or admin approves it before it runs.

## Administer
| Task | Where |
|---|---|
| Invite people, change roles | Team |
| Approve external actions | Approvals |
| Check cost and usage | Billing, Monitoring |
| Investigate a run | Monitoring → Runs & traces |
| See the prompts and SQL behind your own answer | **Developer** in the top bar |
| Find what an error caused | Monitoring → Request lookup (paste the Reference) |
| Check the system and data connections | Monitoring → Health |
| Prove nothing was tampered with | Audit → Verify now |
| Review who did what | Audit (filters, export) |
| Set the workspace AI budget, web research and suggested questions | Settings → AI & research |
| Add or change your AI key | Settings → AI keys |
| Switch features on or off for the workspace | Admin console |
| Switch features for every workspace (platform admins) | Admin console → Platform features |
| See all background jobs (admins) | Jobs |
| Test AI quality | Monitoring → Evaluations |

## Monitor and troubleshoot
Owners and admins open **Monitoring**. The time range and **Auto-refresh** switch are at the top right. The full explanation of every number is in [chapter 10](10-monitoring-and-troubleshooting.md). The short version:

- **Overview:** failure rate, latency, cost, errors by code, blocked queries, quota use, queue and connection health. Amber and red tiles mean look here first.
- **Find the run behind an error.** A red error box ends with **Reference: …**. Copy it, open **Monitoring → Request lookup**, paste it and press **Look up**. You get the runs, jobs and audit events of that request. Click the run to open its trace. You can also search by a run or job id.
- **Read a trace.** **Runs & traces**, filter by status *failed* (or sort by *Slowest*), click a run. The timeline lists each tool call and model call in order with its duration, error code, retries and the SQL. The first red step is normally the cause.
- **Copy a debug bundle.** In the trace press **Copy debug bundle** and paste it into a ticket or message. It holds timings, error codes and SQL text, but no answers, result rows, emails or secrets.
- **Read the Health tab.** Each system check shows pass, warn or fail. For anything not passing, the **How to fix** line says what to change. Under *Data connection health* press **Check now** on a source to test it, or **History** to see earlier checks. Checks run only when someone presses the button or refreshes a schema.
- **Jobs.** Open a job to see every attempt with its worker, outcome and error. A red **stale lock** badge means it has been running over 15 minutes. After fixing the cause, press **Retry**.
- **Platform admins** also see **Logs** (recent server log lines, filter by request id) and **Platform** (process health and all workspaces).

### Audit log
Open **Audit** in the sidebar (needs the audit log feature).

1. Use the filter row: free text, action, actor, resource, outcome, dates, request id, or tick **Sensitive only**. The preset chips cover common questions such as sign-ins, access changes or deletions.
2. **Save** (bookmark button) keeps the current filter in this browser. The address holds the filter too, so you can send a link.
3. Click an event to see who, when, the address, the request id and **What changed** (before and after values). From there you can open the related run or job, or see the other events of the same request.
4. **Activity summary** shows events per day, top actors and actions and the latest sensitive actions.
5. **Verify now** checks that no event was changed or removed. The badge shows when it last ran and the result.
6. **CSV** or **JSON** exports the events that match the current filter (needs the exports feature). Exporting is itself recorded.

## Choose which features are active
Owners and admins open **Admin console** in the sidebar. Each feature has a toggle. A switched-off feature disappears for everyone in the workspace, and its data is kept. Platform admins also get a **Platform features** tab that applies to every workspace. See [chapter 8](08-admin-console-and-feature-switches.md).

## Roles
| Role | Can do |
|---|---|
| Viewer | View shared content |
| Analyst | Ask questions, use web research, build dashboards and reports, see their own jobs |
| Admin | Everything above, plus manage sources, documents, team, approvals, automations, AI settings, the audit log and feature switches |
| Owner | Everything, plus workspace and billing management, and deciding their own approval requests |

Admins can assign only roles below admin. Each workspace must keep at least one owner.

## Theme (dark mode)
NexusAI opens in dark mode by default. Use the Light / Dark / System switch in the top bar (app), the header (landing page) or the top right of the sign-in page. Your choice is saved in the browser. **System** follows your operating system and changes live. Charts switch palettes with the theme.
