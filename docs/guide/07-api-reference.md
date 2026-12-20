# 7. API reference

All endpoints live under `/v1` (plus `/health` and `/ready`). The interactive OpenAPI page is at `/docs` outside production. This page is derived from `backend/app/api/routers/*`.

## Conventions
- **Auth:** an HttpOnly session cookie (`nexus_session`) set at login, or `Authorization: Bearer <token>`.
- **CSRF:** unsafe methods (POST, PUT, PATCH, DELETE) with a cookie must send `X-Requested-With: nexus`.
- **Workspace:** the active workspace comes from the server-side session. Never send an org id. Use `POST /v1/orgs/switch` to change it. Objects of another workspace return `404`.
- **Errors:** `{code, message, request_id, retryable, details}`. Common codes: `feature_disabled` (403, the feature is switched off), `no_workspace` (403), `invalid_state` (409), `invalid_input` (422), rate limited (429).
- **Request IDs:** send `X-Request-ID` or read it from the response.
- **Rate limits:** per user (`NEXUS_RATE_LIMIT_PER_MINUTE`, default 120). Register, login, forgot and reset are also limited per client IP (`NEXUS_AUTH_RATE_LIMIT_PER_MINUTE`, default 20).
- **Roles:** the *Permission* column is the code-level permission (see [roles](05-user-guide.md#roles)). "Member" means any member of the active workspace. *Feature* is the switch that must be on ([chapter 8](08-admin-console-and-feature-switches.md)).

## Health
| Method and path | Notes |
|---|---|
| `GET /health` | Liveness. No auth |
| `GET /ready` | Readiness with a database check. No auth |

## Auth (`/v1/auth`)
| Method and path | Permission | Purpose |
|---|---|---|
| `POST /register` | Public (IP limit) | Create an account and start a session. Accepts an optional invitation token |
| `POST /login` | Public (IP limit) | Sign in. Locks after 8 failed attempts for 15 minutes |
| `POST /logout` | Signed in | End this session |
| `POST /logout-all` | Signed in | End all sessions |
| `GET /me` | Signed in | User, workspaces and active workspace |
| `GET /sessions` | Signed in | Your active sessions |
| `DELETE /sessions/{id}` | Signed in | Revoke one session |
| `POST /verify-email/request` | Signed in | Send a verification email |
| `POST /verify-email/confirm` | Public | Confirm with the emailed token |
| `POST /password/forgot` | Public (IP limit) | Request a reset email. Same reply whether or not the account exists |
| `POST /password/reset` | Public (IP limit) | Set a new password with the token |
| `PATCH /profile` | Signed in | Change your name |
| `POST /password/change` | Signed in | Change password. Other sessions are revoked |

## Workspaces and members
| Method and path | Permission | Feature | Purpose |
|---|---|---|---|
| `POST /orgs` | Signed in | | Create a workspace (max 10 owned). `with_demo_data` adds the sample data when `demo_data` is on |
| `POST /orgs/switch` | Member of target | | Change the active workspace |
| `GET /org` | Member | | Current workspace: role, permissions, settings, effective `features`, AI availability |
| `PATCH /org` | `org.manage` for name and retention (7-3650 days); `ai.configure` for web research and AI settings | | Update settings. The retention value cannot be cleared once set |
| `DELETE /org` | `org.manage` | | Schedule the workspace for deletion |
| `GET /org/members` | `members.manage` | | List members |
| `PATCH /org/members/{id}` | `members.manage` | | Change a role (owners can assign any role, admins only analyst or viewer) |
| `DELETE /org/members/{id}` | Member (yourself), or `members.manage` | | Remove a member or leave. The last owner is protected |
| `GET /org/invitations` | `members.manage` | | Pending invitations |
| `POST /org/invitations` | `members.manage` | `team_invites` | Invite by email |
| `DELETE /org/invitations/{id}` | `members.manage` | | Revoke |
| `GET /invitations/preview?token=` | Public | | Show an invitation |
| `POST /invitations/accept` | Signed in | | Join the workspace |

## Feature switches
| Method and path | Permission | Purpose |
|---|---|---|
| `GET /features` | Member | Effective state of every feature |
| `PUT /features/workspace` | `features.manage` | Set or clear workspace overrides |
| `GET /platform/features` | Platform admin | Platform state, file defaults, config path |
| `PUT /platform/features` | Platform admin | Set or clear platform overrides |

Details in [chapter 8](08-admin-console-and-feature-switches.md).

## Data sources (`/v1/connections`)
| Method and path | Permission | Feature | Purpose |
|---|---|---|---|
| `GET /` | Member | | Sources you may access (by role) |
| `GET /kinds` | Member | | Supported engines, their fields and default schemas |
| `POST /schemas` | `connections.manage` | `data_connections`, `connector.<kind>` | List schemas or databases on an unsaved connection |
| `POST /test` | `connections.manage` | same | Test an unsaved connection |
| `POST /` | `connections.manage` | same | Create a source (tests it, discovers the chosen schemas). Subject to the plan's source quota |
| `GET /{id}` | Member with access | | Details |
| `PATCH /{id}` | `connections.manage` | | Edit settings, chosen schemas, access roles, allowed tables and columns, status |
| `DELETE /{id}` | `connections.manage` | | Remove |
| `GET /{id}/available-schemas` | `connections.manage` | | Schemas available on the saved source |
| `POST /{id}/check` | `connections.manage` | | Health check |
| `POST /{id}/refresh` | `connections.manage` | | Re-discover the schema |
| `GET /{id}/schema` | Member with access | | Latest snapshot, filtered by role access |
| `POST /{id}/notes`, `PUT /{id}/notes/{note_id}`, `DELETE /{id}/notes/{note_id}` | `connections.manage` | | Glossary notes |
| `POST /{id}/query` | `chat.use` | `chat` | Run a manual read-only query (SQL, or a Mongo pipeline as JSON) |

## Chat (`/v1`, feature `chat`)
| Method and path | Permission | Purpose |
|---|---|---|
| `GET /conversations` | `chat.use` | Your conversations (`q` to search) |
| `POST /conversations` | `chat.use` | Start one, optionally pinning sources |
| `GET /conversations/{id}` | `chat.use` | Messages |
| `PATCH /conversations/{id}` | `chat.use` | Rename or change pinned sources |
| `DELETE /conversations/{id}` | `chat.use` | Delete |
| `POST /conversations/{id}/messages` | `chat.use` | Ask a question. Streams Server-Sent Events: `run`, `step`, `artifact`, `token`, `done` |
| `POST /conversations/{id}/messages/{msg_id}/edit` | `chat.use` | Edit a question and re-run |
| `POST /conversations/{id}/regenerate` | `chat.use` | Re-run the last question |
| `POST /runs/{run_id}/cancel` | `chat.use` | Cancel a run |
| `POST /messages/{msg_id}/feedback` | `chat.use` | Thumbs up or down |
| `GET /messages/{msg_id}/export` | `chat.use` + feature `exports` | Export an answer as text |

## Documents (`/v1/documents`, feature `documents`)
| Method and path | Permission | Purpose |
|---|---|---|
| `GET /` | Member | List (`q`, `include_old_versions`). Filtered by role access |
| `POST /` | `documents.manage` | Upload (multipart). Indexing runs as a job |
| `POST /{id}/replace` | `documents.manage` | Upload a new version |
| `GET /{id}` | Member | Details and version history |
| `GET /{id}/content` | Member | Parsed text |
| `GET /{id}/download` | Member | Original file |
| `PATCH /{id}` | `documents.manage` | Rename, change which roles can see it |
| `POST /{id}/retry`, `POST /{id}/cancel` | `documents.manage` | Retry or cancel indexing |
| `DELETE /{id}` | `documents.manage` | Delete |

## Dashboards (`/v1/dashboards`, feature `dashboards`)
| Method and path | Permission | Purpose |
|---|---|---|
| `GET /`, `GET /{id}` | Member | Your dashboards and those shared with the workspace (owners and admins see all). Widgets from sources the viewer cannot access are blanked |
| `POST /` | `dashboards.create` | Create |
| `PATCH /{id}` | Member (owner of the dashboard, or admin) | Rename, visibility, date range (`YYYY-MM-DD`), layout |
| `DELETE /{id}` | Member (owner or admin) | Delete |
| `POST /{id}/widgets` | `dashboards.create` | Add a widget (validated SQL) |
| `PATCH /{id}/widgets/{wid}`, `DELETE /{id}/widgets/{wid}` | Member (owner or admin) | Edit or remove a widget |
| `POST /{id}/refresh` | Member | Re-run widgets |
| `POST /{id}/generate` | `dashboards.create` | Propose widgets with the model (job) |
| `GET /{id}/export?format=json\|csv` | Member + feature `exports` | Export only the widgets the viewer may read |

## Reports (`/v1/reports`, feature `reports`)
| Method and path | Permission | Purpose |
|---|---|---|
| `GET /templates` | Member | Report templates |
| `GET /`, `GET /{id}` | Member | List, view |
| `POST /` | `reports.create` | Generate (job) |
| `PATCH /{id}` | Member (owner or admin) | Edit title, content, visibility (`private` or `org`) |
| `POST /{id}/regenerate` | `reports.create` | Regenerate |
| `DELETE /{id}` | Member (owner or admin) | Delete |
| `GET /{id}/export?format=md\|html\|docx` | Member + feature `exports` | Download |
| `POST /{id}/send` | `reports.create` | Request emailing the report. Creates an approval (202). Needs `approvals` |

## Automations (`/v1/automations`, feature `automations`)
| Method and path | Permission | Purpose |
|---|---|---|
| `GET /` | Member | List |
| `POST /` | `automations.manage` | Create (draft). Cron minimum interval is 1 hour, UTC |
| `PATCH /{id}` | `automations.manage` | Edit. Changing the schedule or content of a pending or active automation withdraws a pending approval |
| `POST /{id}/activate` | `automations.manage` | Request activation. Creates an approval. Needs `approvals` |
| `POST /{id}/pause` | `automations.manage` | Pause |
| `POST /{id}/run` | `automations.manage` | Run now |
| `GET /{id}/history` | Member | Past runs |
| `DELETE /{id}` | `automations.manage` | Delete |

## Approvals (`/v1/approvals`, feature `approvals`)
| Method and path | Permission | Purpose |
|---|---|---|
| `GET /` | Member | List. Deciders (owner, admin) see all, others only their own requests. Expired requests are marked on the way |
| `POST /{id}` | `approvals.decide` | `{"decision": "approve"|"reject", "note"}`. Not on your own request unless you are an owner. Executes once |
| `POST /{id}/cancel` | Requester or decider | Cancel a pending request |

A report-email approval executes only if the report is unchanged since the request (content hash). An activation approval executes only if the automation is still pending that same approval.

## Jobs (`/v1/jobs`)
Owners and admins see all jobs of the workspace. Everyone else sees and manages only jobs they created (others return 404 or 403).

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /` | `jobs.view` | List (`status`, `kind`) |
| `GET /{id}` | Member | One job |
| `POST /{id}/cancel` | `jobs.view` | Cancel queued or running |
| `POST /{id}/retry` | `jobs.view` | Retry failed or cancelled |

## Billing (`/v1/billing`, feature `billing`)
| Method and path | Permission | Purpose |
|---|---|---|
| `GET /` | Member | Plan, usage, quotas, history |
| `POST /plan` | `billing.manage` (owner) | Change plan. Recorded, not charged |

## Audit (`/v1/audit`, feature `audit_log`)
| Method and path | Permission | Purpose |
|---|---|---|
| `GET /` | `audit.view` | Events (filter by `action`, `actor`, `outcome`, `since`, `until`; page with `before_id`). Up to 500 per call |
| `GET /verify` | `audit.view` | Verify the hash chain |
| `GET /export` | `audit.view` + feature `exports` | CSV. Cells that start with `= + - @` are prefixed with `'` so spreadsheets don't run them |

## Monitoring and platform (`/v1/admin`, `/v1/platform`)
| Method and path | Permission | Feature | Purpose |
|---|---|---|---|
| `GET /admin/overview` | `audit.view` | | Usage, cost, latency and jobs |
| `GET /admin/runs`, `GET /admin/runs/{id}` | `audit.view` | | Runs and a full trace |
| `GET /admin/evals`, `GET /admin/evals/{id}` | `ai.configure` | `evaluations` | Past evaluation runs of this workspace |
| `POST /admin/evals` | `ai.configure` | `evaluations` | Start an evaluation (job). Suites: `policy`, `retrieval`, `sql`, `rag`, `agent` |
| `GET /platform/orgs` | Platform admin | | Counts and health per workspace, never content |

## Personal AI keys (`/v1/me/ai-keys`, feature `personal_ai_keys`)
All endpoints act only on the signed-in user's own keys.

| Method and path | Purpose |
|---|---|
| `GET /providers` | Supported providers and whether each needs a key or a server address |
| `GET /` | Your saved keys (only the last four characters are shown) |
| `POST /models` | Validate a key and list its models, before saving |
| `GET /{id}/models` | List models for a saved key |
| `POST /` | Save a key and choose fast and smart models. Replaces an existing key for that provider |
| `PATCH /{id}` | Replace the key, address or models, or activate. Only one key is active |
| `DELETE /{id}` | Delete |

## Notifications and development
| Method and path | Purpose |
|---|---|
| `GET /notifications` | Your notifications in the workspace |
| `POST /notifications/{id}/read`, `POST /notifications/read-all` | Mark read |
| `GET /dev/mailbox` | Your recent outgoing emails. Only when `NEXUS_MAILER=console` and not in production |
