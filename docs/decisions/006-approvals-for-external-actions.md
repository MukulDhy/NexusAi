# Decision 006: Human approval for actions that leave the system or run unattended

Any action that sends data outside NexusAI (emailing a report) or starts unattended recurring work (activating an automation) creates an approval request with destination, details, risks and an expiry. Only owners and admins can approve. Execution happens once, recorded by `executed_at`.

**Why:** the model must never be the sole authority for consequential actions, and external disclosure needs an accountable human decision recorded in the audit log.

**Cost:** extra friction for routine sends. A future policy engine could pre-approve specific destinations (for example internal domains) per workspace.
