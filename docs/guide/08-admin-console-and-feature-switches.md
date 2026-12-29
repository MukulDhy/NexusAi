# 8. Admin console and feature switches

Feature switches let administrators decide which parts of NexusAI are active. They exist at two levels:

| Level | Who sets it | Where | Scope |
|---|---|---|---|
| **Platform** | Platform admins | `backend/config/features.json` (defaults) and **Admin console → Platform features** (overrides) | Every workspace |
| **Workspace** | Workspace owners and admins (permission `features.manage`) | **Admin console → Workspace features** | One workspace |

**A feature is active in a workspace only if it is on at both levels**: `effective = platform AND workspace`. A feature switched off at platform level cannot be switched on by any workspace. A child feature (the `connector.*` keys) is also off when its parent (`data_connections`) is off.

Not switchable: sign-in, workspaces, roles, security controls, the Admin console itself, and the *writing* of audit events. Turning off `audit_log` hides the viewer only. Events are still recorded.

Implementation: `backend/app/features.py` (registry and rules), `backend/app/api/routers/features.py` (endpoints), `frontend/src/pages/AdminConsole.tsx` (page).

## What a disabled feature does
- **API:** routes of that feature return `403` with code `feature_disabled` and a message naming who turned it off (platform or workspace administrator).
- **UI:** navigation entries disappear. If someone opens the page by URL, they see "Feature disabled by your administrator". Setup-wizard steps for disabled features are skipped.
- **Background work:** report generation, dashboard generation, evaluation runs and scheduled automation runs check the switch again when they run, so a job queued earlier stops cleanly.
- **Data is kept.** Switching a feature off never deletes anything. Switching it back on restores access.

## Platform admins
A platform admin is a user with `is_platform_admin = true`. There is no screen or API to grant it. Set it directly in the application database:

```sql
UPDATE users SET is_platform_admin = true WHERE email = 'you@example.com';
```

Reload the app and the **Platform features** tab appears in the Admin console, along with the **Platform** tab under Monitoring (per-workspace health, never content).

## Where to open it
**Admin console** in the sidebar (route `/app/admin-console`). It shows for owners and admins. Other members see a notice. Features are grouped (Analysis, Output, Workflow, Data, Governance). Each row has a toggle and a one-line description.

On the **Platform features** tab, a row marked *Overridden (file: on/off)* differs from the config file. **Reset** removes the override so the file value applies again.

## The config file
`backend/config/features.json` holds the platform defaults. JSON has no comments, so every key is explained here. The shipped file has every feature on. A missing key falls back to `true`, except `developer_panel`, which falls back to `false`.

```json
{
  "chat": true,
  "documents": true,
  "research": true,
  "dashboards": true,
  "reports": true,
  "automations": true,
  "approvals": true,
  "evaluations": true,
  "audit_log": true,
  "billing": true,
  "team_invites": true,
  "developer_panel": true,
  "personal_ai_keys": true,
  "data_connections": true,
  "connector.postgres": true,
  "connector.mysql": true,
  "connector.mssql": true,
  "connector.mongodb": true,
  "demo_data": true,
  "exports": true
}
```

Rules:
- Values must be `true` or `false`. Other types and unknown keys are ignored (unknown keys are logged as a warning).
- If the file is missing or not valid JSON, every feature except `developer_panel` defaults to on. An unreadable file also logs a warning.
- The file is re-read when it changes. No restart is needed.
- Set `NEXUS_FEATURES_FILE` to use a file at another path.
- A value saved in the Admin console (stored in the `platform_settings` table) takes precedence over the file until you reset it.
- **Docker:** the API image ships `config/features.json` with every feature on. To use your own file, mount it into the container (for example at `/app/features.json`) and set `NEXUS_FEATURES_FILE=/app/features.json` for the `api` and `worker` services. Or use the Platform features tab, which needs no file.

## Feature reference

| Key | Label | What it controls |
|---|---|---|
| `chat` | Ask your data | Everything under `/v1/conversations`, run cancel, message feedback, the manual query runner (`POST /v1/connections/{id}/query`), the Ask page and the chat shortcuts on Home |
| `documents` | Documents | Upload, list, view, download, replace, retry and delete (`/v1/documents`), the Documents page, the "Upload documents" wizard step, and the use of documents in answers |
| `research` | Web research | Web search inside answers and the Research page. It also needs a search provider on the server and the workspace toggle in Settings → AI & research |
| `dashboards` | Dashboards | `/v1/dashboards` (create, widgets, refresh, generate), the Dashboards pages and **Save to dashboard** in chat |
| `reports` | Reports | `/v1/reports` (create, regenerate, send) and the Reports pages. Report generation jobs also check it |
| `exports` | Exports | Download endpoints only: chat answer export, dashboard export (JSON, CSV), report export (MD, HTML, DOCX) and audit CSV export |
| `automations` | Automations | `/v1/automations` and the Automations page. Scheduled runs are skipped while it is off |
| `approvals` | Approvals | `/v1/approvals`, the Approvals page, and creating approval requests (see caveat below) |
| `evaluations` | Evaluations | The Evaluations tab under Monitoring and `/v1/admin/evals` |
| `data_connections` | Data connections | Testing, schema discovery and creating data sources. Parent of the four `connector.*` keys. Existing sources can still be viewed, edited and queried |
| `connector.postgres` | PostgreSQL | Allows creating or testing PostgreSQL sources |
| `connector.mysql` | MySQL | Same, for MySQL/MariaDB |
| `connector.mssql` | SQL Server | Same, for SQL Server |
| `connector.mongodb` | MongoDB | Same, for MongoDB |
| `demo_data` | Demo data | Whether "Include demo data" creates the sample workspace data. Checked when a workspace is created, and only at platform level |
| `audit_log` | Audit log viewer | `/v1/audit` (list, verify, export) and the Audit page. Events are always recorded |
| `team_invites` | Team invitations | Sending invitations (`POST /v1/org/invitations`). Existing members, role changes and invitation acceptance still work |
| `billing` | Billing & plans | `/v1/billing` and the Usage & billing page. Plan quotas are still enforced |
| `developer_panel` | Developer panel | The Developer button and right-hand panel (owners and admins), `GET /v1/messages/{id}/trace`, and recording of traces |
| `personal_ai_keys` | Personal AI keys | `/v1/me/ai-keys`, the Settings → AI keys tab, and the "Your AI key" wizard step |

## Caveats
- **Approvals off makes two actions unusable.** Emailing a report and activating an automation both create an approval first. With `approvals` off, they return `feature_disabled`. Scheduled and manual-run automations that are already active keep running.
- **`personal_ai_keys` off does not remove saved keys.** It hides the screen and blocks the key endpoints, but a key a user already saved is still used for their requests. To stop that, the user must delete the key.
- **`demo_data` is platform-level.** A workspace override has no effect. A workspace is created before it has any overrides.
- **`documents` off also stops answers from using documents.** The indexed files are kept and are used again when it is switched back on.
- **`developer_panel` stores more data.** While it is on, each question an owner or admin asks saves its prompts, SQL, up to 20 rows per query and log lines with the answer. They are deleted with the conversation. Switching it off stops recording and hides existing traces but does not delete them.
- **`data_connections` / `connector.*` off blocks new sources only.** Sources that exist keep working.
- **`research` also depends on setup.** Enabling it does not turn web research on by itself.
- **A switch only removes access.** It never grants a role something its permissions don't allow.

## API
| Method and path | Who | Purpose |
|---|---|---|
| `GET /v1/features` | Any member | Effective state per feature: `enabled`, `platform_enabled`, `workspace_enabled`, `disabled_by` (`platform`, `workspace` or null), plus `can_manage` |
| `PUT /v1/features/workspace` | `features.manage` (owner, admin) | Body `{"features": {"reports": false, "chat": null}}`. `true`/`false` sets an override, `null` removes it. Unknown keys return 422 |
| `GET /v1/platform/features` | Platform admin | Platform state, the file default for each key, whether it is overridden, and the config file path |
| `PUT /v1/platform/features` | Platform admin | Same body shape. Applies to every workspace |

`GET /v1/org` also returns a `features` map of effective booleans, which the web app uses to hide navigation. Every change is written to the audit log as `feature.updated` with the before and after values. Platform changes go to the platform's own audit chain.
