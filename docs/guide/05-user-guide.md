# 5. User guide

## First run
1. **Create an account** and verify your email (in development, open Settings → Dev mailbox).
2. The **setup wizard** has five steps: **Workspace → Your AI key → Connect data → Upload policies → Start asking**. You can skip steps and finish them later.
3. Tick **Include demo data** to try the product immediately.

## Connect a database
1. **Sources → Add source** and choose the type.
2. Enter the connection details, then press **Test connection**. Fix any error shown.
3. Press **Next** to list the schemas or databases, then tick the ones the AI may use.
4. Save. NexusAI reads the structure and builds a versioned snapshot.
5. Later, change the included schemas, role access and allowed tables/columns in the source's **Access** tab.
6. Add glossary notes ("active customer = ordered in the last 90 days") so answers follow your definitions.

## Upload documents
**Documents → Upload.** Wait for the status to become *indexed*. Use *Replace* for a new version. Set which roles may see each file.

## Ask questions
- Open **Chat** and type a question. Pin sources if you want to limit where it looks.
- Open the steps, SQL and citations to check how the answer was built.
- Good questions are specific: *"Compare return rates by product category for Q3 2026 and explain the highest one using the refund policy."*
- Stop a run, edit a question, or regenerate an answer if needed.

## Build a dashboard
**Dashboards → New.** Add widgets with SQL, or choose **Generate**. Set the date range, then arrange the widgets.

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
| Prove nothing was tampered with | Audit → Verify |
| Set the workspace AI budget and web research | Settings → AI & research |
| Add or change your AI key | Settings → AI keys |
| Test AI quality | Monitoring → Evaluations |

## Roles
| Role | Can do |
|---|---|
| Viewer | View shared content |
| Analyst | Ask questions, build dashboards and reports, upload documents |
| Admin | Everything above, plus manage sources, team, approvals, automations and settings |
| Owner | Everything, plus workspace and billing management |

Admins can assign only roles below admin. Each workspace must keep at least one owner.
