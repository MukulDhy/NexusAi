# Decision 006: Human approval for actions that leave the system or run unattended

Any action that sends data outside NexusAI (emailing a report) or starts unattended recurring work (activating an automation) creates an approval request with destination, details, risks and an expiry. Only owners and admins can approve. Execution happens once, recorded by `executed_at`.

**Why:** the model must never be the sole authority for consequential actions, and external disclosure needs an accountable human decision recorded in the audit log.

**Cost:** extra friction for routine sends. A future policy engine could pre-approve specific destinations (for example internal domains) per workspace.

## Update: integrity at execution
An approval authorises a specific thing, not a name. A report-email approval stores a SHA-256 of the report content, and sending is refused if the report changed since. An automation-activation approval runs only if the automation is still waiting on that same approval, and editing a waiting automation cancels the request. Creating approvals requires the `approvals` feature to be on ([ADR 008](008-feature-switches.md)), so with it off those two actions are unavailable rather than unapproved.
