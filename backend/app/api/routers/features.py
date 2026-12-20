"""Feature switches: workspace view/edit and platform-admin overrides. See app.features."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, field_validator

from app import features as fx
from app.api.deps import DB, Auth, TenantContext, require
from app.api.errors import Forbidden
from app.security.rbac import Perm
from app.services.audit import audit

router = APIRouter(prefix="/v1", tags=["features"])


class FeaturesIn(BaseModel):
    """key -> true/false; null removes the override (falls back to the default)."""

    model_config = ConfigDict(extra="forbid")
    features: dict[str, bool | None]

    @field_validator("features")
    @classmethod
    def known(cls, v):
        unknown = sorted(k for k in v if k not in fx.REGISTRY)
        if unknown:
            raise ValueError(f"Unknown feature(s): {', '.join(unknown)}")
        return v


def _meta(f: fx.Feature) -> dict:
    return {"key": f.key, "label": f.label, "description": f.description, "group": f.group, "parent": f.parent}


def workspace_view(db, t: TenantContext) -> dict:
    eff = fx.effective(db, t.org)
    return {"features": [{**_meta(f), **eff[f.key]} for f in fx.FEATURES],
            "enabled": {k: v["enabled"] for k, v in eff.items()},
            "can_manage": t.can(Perm.FEATURES_MANAGE)}


def platform_view(db) -> dict:
    over, defaults = fx.platform_overrides(db), fx.file_defaults()
    state = fx.platform_state(db)
    return {"features": [{**_meta(f), "enabled": state[f.key], "file_default": defaults.get(f.key, f.default),
                          "overridden": f.key in over} for f in fx.FEATURES],
            "config_file": str(fx.features_file())}


@router.get("/features")
def get_features(db: DB, t: TenantContext = require(Perm.VIEW)):
    return workspace_view(db, t)


@router.put("/features/workspace")
def put_workspace_features(body: FeaturesIn, db: DB, t: TenantContext = require(Perm.FEATURES_MANAGE)):
    before = fx.workspace_overrides(t.org)
    after = fx.set_workspace_overrides(t.org, body.features)
    audit(db, "feature.updated", **t.audit_kwargs(), resource_type="organization", resource_id=t.org_id,
          details={"scope": "workspace", "before": before, "after": after})
    return workspace_view(db, t)


def _platform_admin(auth: Auth) -> None:
    if not auth.user.is_platform_admin:
        raise Forbidden("Platform administrators only.")


@router.get("/platform/features")
def get_platform_features(auth: Auth, db: DB):
    _platform_admin(auth)
    return platform_view(db)


@router.put("/platform/features")
def put_platform_features(body: FeaturesIn, auth: Auth, db: DB):
    _platform_admin(auth)
    before = fx.platform_overrides(db)
    after = fx.set_platform_overrides(db, body.features, auth.user.id)
    # Platform changes go to the platform's own org-less audit chain.
    audit(db, "feature.updated", org_id=None, actor_id=auth.user.id, actor_email=auth.user.email, ip=auth.ip,
          resource_type="platform", details={"scope": "platform", "before": before, "after": after})
    return platform_view(db)

