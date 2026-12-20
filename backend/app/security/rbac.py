"""Role-based access control. The single source of truth for who may do what.

Authorization is enforced here, in application code, for every route and tool call —
never delegated to the language model.
"""

from enum import Enum


class Role(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"
    ANALYST = "analyst"
    VIEWER = "viewer"


RANK = {Role.VIEWER: 0, Role.ANALYST: 1, Role.ADMIN: 2, Role.OWNER: 3}


class Perm(str, Enum):
    ORG_MANAGE = "org.manage"  # rename/delete org, billing, transfer ownership
    BILLING_MANAGE = "billing.manage"
    MEMBERS_MANAGE = "members.manage"  # invite/remove members, change roles (below own rank)
    CONNECTIONS_MANAGE = "connections.manage"
    DOCUMENTS_MANAGE = "documents.manage"
    AI_CONFIGURE = "ai.configure"
    AUDIT_VIEW = "audit.view"
    APPROVALS_DECIDE = "approvals.decide"
    AUTOMATIONS_MANAGE = "automations.manage"
    CHAT = "chat.use"  # ask questions / run analysis
    REPORTS_CREATE = "reports.create"
    DASHBOARDS_CREATE = "dashboards.create"
    RESEARCH = "research.use"
    VIEW = "content.view"  # see shared dashboards/reports, document list
    JOBS_VIEW = "jobs.view"
    FEATURES_MANAGE = "features.manage"  # switch features on/off for the workspace


_ANALYST = {Perm.CHAT, Perm.REPORTS_CREATE, Perm.DASHBOARDS_CREATE, Perm.RESEARCH, Perm.VIEW, Perm.JOBS_VIEW}
_ADMIN = _ANALYST | {
    Perm.MEMBERS_MANAGE,
    Perm.CONNECTIONS_MANAGE,
    Perm.DOCUMENTS_MANAGE,
    Perm.AI_CONFIGURE,
    Perm.AUDIT_VIEW,
    Perm.APPROVALS_DECIDE,
    Perm.AUTOMATIONS_MANAGE,
    Perm.FEATURES_MANAGE,
}

ROLE_PERMS: dict[Role, set[Perm]] = {
    Role.VIEWER: {Perm.VIEW},
    Role.ANALYST: _ANALYST,
    Role.ADMIN: _ADMIN,
    Role.OWNER: _ADMIN | {Perm.ORG_MANAGE, Perm.BILLING_MANAGE},
}


def has_perm(role: str, perm: Perm) -> bool:
    return perm in ROLE_PERMS.get(Role(role), set())


def can_assign(actor_role: str, target_role: str) -> bool:
    """Owners can assign any role; admins can assign analyst/viewer only."""
    actor, target = Role(actor_role), Role(target_role)
    if actor == Role.OWNER:
        return True
    return actor == Role.ADMIN and RANK[target] < RANK[Role.ADMIN]


def role_can_access_source(role: str, access_roles: list[str]) -> bool:
    """Owners and admins see every source in their org; others need an explicit grant."""
    if Role(role) in (Role.OWNER, Role.ADMIN):
        return True
    return role in (access_roles or [])
