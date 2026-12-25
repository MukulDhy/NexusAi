"""Feature switches: a code-defined registry plus two layers of on/off state.

Platform layer   defaults from config/features.json (override path with NEXUS_FEATURES_FILE),
                 overridden by platform admins via the `platform_settings` table.
Workspace layer  org.settings["features"], editable by workspace owners/admins.

effective = platform_enabled AND workspace_enabled (AND the parent feature, for connector.*).
A feature that is off at platform level cannot be switched on by any workspace.
Core capabilities (login, workspace, security, audit *writing*, the admin console) are not switchable.
"""

import json
import logging
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import DB, Auth
from app.api.errors import AppError
from app.config import BACKEND_DIR
from app.models import Organization, PlatformSetting

log = logging.getLogger("nexus.features")


@dataclass(frozen=True)
class Feature:
    key: str
    label: str
    description: str
    group: str
    parent: str | None = None
    default: bool = True


FEATURES: list[Feature] = [
    Feature("chat", "Ask your data", "Conversational questions over data sources and documents.", "Analysis"),
    Feature("documents", "Documents", "Upload, index and search documents.", "Analysis"),
    Feature("research", "Web research", "Let the assistant search the web (also needs a search provider and the workspace web-research setting).", "Analysis"),
    Feature("dashboards", "Dashboards", "Create, generate and refresh dashboards.", "Output"),
    Feature("reports", "Reports", "Generate and send reports.", "Output"),
    Feature("exports", "Exports", "Download dashboards, reports, answers and audit logs.", "Output"),
    Feature("automations", "Automations", "Scheduled reports and metric alerts.", "Workflow"),
    Feature("approvals", "Approvals", "Human approval for sensitive actions (sending reports, activating automations).", "Workflow"),
    Feature("evaluations", "Evaluations", "Run quality evaluation suites.", "Workflow"),
    Feature("data_connections", "Data connections", "Connect and manage external databases.", "Data"),
    Feature("connector.postgres", "PostgreSQL", "Allow PostgreSQL data sources.", "Data", parent="data_connections"),
    Feature("connector.mysql", "MySQL", "Allow MySQL data sources.", "Data", parent="data_connections"),
    Feature("connector.mssql", "SQL Server", "Allow SQL Server data sources.", "Data", parent="data_connections"),
    Feature("connector.mongodb", "MongoDB", "Allow MongoDB data sources.", "Data", parent="data_connections"),
    Feature("demo_data", "Demo data", "Offer the sample dataset when creating a workspace.", "Data"),
    Feature("audit_log", "Audit log viewer", "View and verify the audit log. Audit events are always recorded.", "Governance"),
    Feature("team_invites", "Team invitations", "Invite people to a workspace.", "Governance"),
    Feature("billing", "Billing & plans", "Plan and usage pages.", "Governance"),
    Feature("developer_panel", "Developer panel", "Show owners and admins the prompts, SQL, results and logs behind each answer.", "Governance", default=False),
    Feature("personal_ai_keys", "Personal AI keys", "Let users bring their own model-provider keys.", "Governance"),
]
REGISTRY: dict[str, Feature] = {f.key: f for f in FEATURES}


class FeatureDisabled(AppError):
    status, code = 403, "feature_disabled"


# ---------------- platform layer ----------------

_file_cache: tuple[str, float, dict[str, bool]] | None = None


def features_file() -> Path:
    return Path(os.environ.get("NEXUS_FEATURES_FILE") or BACKEND_DIR / "config" / "features.json")


def file_defaults() -> dict[str, bool]:
    """Platform defaults from the config file; a missing/invalid file means registry defaults."""
    global _file_cache
    p = features_file()
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return {}
    if _file_cache and _file_cache[0] == str(p) and _file_cache[1] == mtime:
        return _file_cache[2]
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        data = {k: v for k, v in raw.items() if k in REGISTRY and isinstance(v, bool)}
        for k in raw:
            if k not in REGISTRY:
                log.warning("features file %s: unknown feature %r ignored", p, k)
    except (OSError, ValueError, AttributeError):
        log.warning("features file %s is unreadable; using registry defaults", p)
        data = {}
    _file_cache = (str(p), mtime, data)
    return data


def platform_overrides(db: Session) -> dict[str, bool]:
    row = db.get(PlatformSetting, "features")
    return {k: v for k, v in ((row.value if row else None) or {}).items() if k in REGISTRY and isinstance(v, bool)}


def platform_state(db: Session) -> dict[str, bool]:
    defaults, over = file_defaults(), platform_overrides(db)
    return {f.key: over.get(f.key, defaults.get(f.key, f.default)) for f in FEATURES}


def set_platform_overrides(db: Session, changes: dict[str, bool | None], user_id: uuid.UUID | None) -> dict[str, bool]:
    over = platform_overrides(db)
    for k, v in changes.items():
        if v is None:
            over.pop(k, None)
        else:
            over[k] = v
    row = db.get(PlatformSetting, "features")
    if row:
        row.value, row.updated_by = over, user_id
    else:
        db.add(PlatformSetting(key="features", value=over, updated_by=user_id))
    db.flush()
    return over


# ---------------- workspace layer + effective state ----------------


def workspace_overrides(org: Organization) -> dict[str, bool]:
    raw = (org.settings or {}).get("features") or {}
    return {k: v for k, v in raw.items() if k in REGISTRY and isinstance(v, bool)}


def set_workspace_overrides(org: Organization, changes: dict[str, bool | None]) -> dict[str, bool]:
    over = workspace_overrides(org)
    for k, v in changes.items():
        if v is None:
            over.pop(k, None)
        else:
            over[k] = v
    org.settings = {**(org.settings or {}), "features": over}
    return over


def effective(db: Session, org: Organization | None) -> dict[str, dict]:
    """key -> {enabled, platform_enabled, workspace_enabled, disabled_by}. `org` None = platform only."""
    plat = platform_state(db)
    ws = workspace_overrides(org) if org else {}
    out: dict[str, dict] = {}
    for f in FEATURES:  # parents are listed before their children
        p = plat[f.key]
        w = ws.get(f.key, True)
        disabled_by = "platform" if not p else ("workspace" if not w else None)
        if disabled_by is None and f.parent and not out[f.parent]["enabled"]:
            disabled_by = out[f.parent]["disabled_by"]
        out[f.key] = {"enabled": disabled_by is None, "platform_enabled": p, "workspace_enabled": w,
                      "disabled_by": disabled_by}
    return out


def is_enabled(db: Session, org: Organization | uuid.UUID | None, key: str) -> bool:
    if isinstance(org, uuid.UUID):
        org = db.get(Organization, org)
    return effective(db, org)[key]["enabled"]


def ensure_enabled(db: Session, org: Organization | uuid.UUID | None, key: str) -> None:
    if isinstance(org, uuid.UUID):
        org = db.get(Organization, org)
    state = effective(db, org)[key]
    if not state["enabled"]:
        who = "the platform administrator" if state["disabled_by"] == "platform" else "a workspace administrator"
        raise FeatureDisabled(f"{REGISTRY[key].label} is turned off by {who}.", details=[{"feature": key}])


def feature_gate(key: str):
    """FastAPI dependency: 403 `feature_disabled` unless the feature is on for the session's workspace.
    Authentication runs first; workspace membership is checked by the route's own Tenant dependency."""
    assert key in REGISTRY, key

    def dep(auth: Auth, db: DB) -> None:
        org_id = auth.session.active_org_id
        ensure_enabled(db, db.get(Organization, org_id) if org_id else None, key)

    return Depends(dep)


def require_feature(key: str):
    return feature_gate(key)
