# ADR 008: Two-layer feature switches decided by administrators

**Status:** Accepted

## Context
Deployments differ in what they want to offer. An operator may not want web research or model-provider keys at all. A workspace may want to hide dashboards or exports from its team. Hiding menu items is not enough: a hidden feature must also refuse API calls.

## Decision
- A code-defined registry (`app/features.py`) lists the switchable features. Core capabilities (sign-in, workspaces, security controls, audit *recording*, the admin console) are not in it.
- Two layers: **platform** and **workspace**. `effective = platform AND workspace`. A platform "off" cannot be overridden by a workspace.
- Platform defaults come from a JSON file (`backend/config/features.json`, path override `NEXUS_FEATURES_FILE`) that operators can version and review. Platform admins can override any key at runtime in the `platform_settings` table, and reset it to fall back to the file. Workspace choices live in `organizations.settings["features"]`.
- Enforcement is on the server: routers carry a `feature_gate` dependency that returns 403 `feature_disabled`, and background handlers re-check. The frontend reads the effective map from `GET /v1/org` to hide navigation and wrap pages, but is not trusted.
- Switching off hides and blocks. It never deletes data.
- `features.manage` (owner, admin) controls workspace switches. Platform switches need `users.is_platform_admin`, which is set in the database only.
- Every change is audited as `feature.updated`, with before and after values.

## Consequences
- Adding a feature means adding a registry entry, a gate, and a line in `features.json` and the guide.
- Some gates are intentionally narrow. Turning off `documents` blocks document management but not search over what is already indexed. Turning off `personal_ai_keys` blocks the key screen but not keys already saved. Turning off `approvals` makes the two actions that need an approval unusable. These are documented in the guide, and could be tightened later.
- The Docker image doesn't ship the JSON file, so containerised deployments mount one or use the console.
