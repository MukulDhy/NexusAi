"""Subscription plans, usage and billing history."""

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.api.deps import DB, Tenant, require, TenantContext
from app.features import feature_gate
from app.api.errors import AppError
from app.models import BillingEvent, ModelCall, UsageEvent, utcnow
from app.security.rbac import Perm
from app.services.audit import audit
from app.services.plans import PLANS, current_usage, limits_for

router = APIRouter(prefix="/v1/billing", tags=["billing"], dependencies=[feature_gate("billing")])


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: Literal["free", "team", "business"]
    idempotency_key: str = Field(min_length=8, max_length=100)


@router.get("")
def overview(db: DB, t: TenantContext = require(Perm.VIEW)):
    usage, limits = current_usage(db, t.org), limits_for(t.org)
    since = utcnow() - timedelta(days=30)
    daily = db.execute(
        select(func.date_trunc("day", UsageEvent.created_at).label("d"), UsageEvent.metric,
               func.sum(UsageEvent.quantity), func.sum(UsageEvent.cost_usd))
        .where(UsageEvent.org_id == t.org_id, UsageEvent.created_at >= since).group_by("d", UsageEvent.metric).order_by("d")
    ).all()
    by_model = db.execute(
        select(ModelCall.provider, ModelCall.model, func.count(), func.sum(ModelCall.tokens_in), func.sum(ModelCall.tokens_out),
               func.sum(ModelCall.cost_usd), func.avg(ModelCall.latency_ms))
        .where(ModelCall.org_id == t.org_id, ModelCall.created_at >= since).group_by(ModelCall.provider, ModelCall.model)
    ).all()
    events = db.scalars(select(BillingEvent).where(BillingEvent.org_id == t.org_id).order_by(BillingEvent.created_at.desc()).limit(50)).all()
    warnings = [f"{k.replace('_', ' ')} at {round(usage[k] / limits[k] * 100)}% of plan limit"
                for k in limits if limits[k] and usage.get(k) is not None and usage[k] / limits[k] >= 0.8]
    return {
        "plan": t.org.plan, "plan_name": PLANS[t.org.plan]["name"], "limits": limits, "usage": usage, "warnings": warnings,
        "plans": [{"code": k, **v} for k, v in PLANS.items()],
        "daily": [{"date": d.date().isoformat(), "metric": m, "quantity": float(q or 0), "cost_usd": round(float(c or 0), 5)}
                  for d, m, q, c in daily],
        "by_model": [{"provider": p, "model": m, "calls": n, "tokens_in": int(ti or 0), "tokens_out": int(to or 0),
                      "cost_usd": round(float(c or 0), 5), "avg_latency_ms": int(lat or 0)} for p, m, n, ti, to, c, lat in by_model],
        "history": [{"id": str(e.id), "kind": e.kind, "plan": e.plan, "amount_cents": e.amount_cents, "description": e.description,
                     "created_at": e.created_at.isoformat()} for e in events],
        "payment_processor": None,
    }


@router.post("/plan")
def change_plan(body: PlanIn, db: DB, t: TenantContext = require(Perm.BILLING_MANAGE)):
    key = f"plan:{t.org_id}:{body.idempotency_key}"
    existing = db.scalar(select(BillingEvent).where(BillingEvent.idempotency_key == key))
    if existing:
        return {"ok": True, "plan": existing.plan, "duplicate": True}
    if body.plan == t.org.plan:
        raise AppError("You are already on this plan.", code="invalid_state", status=409)
    new_limits, usage = PLANS[body.plan]["limits"], current_usage(db, t.org)
    over = [k for k in ("members", "connections", "storage_mb", "automations") if usage[k] > new_limits[k]]
    if over:
        raise AppError("Reduce usage before downgrading: " + ", ".join(k.replace("_", " ") for k in over) + ".",
                       code="downgrade_blocked", status=409)
    old = t.org.plan
    db.execute(insert(BillingEvent).values(
        org_id=t.org_id, kind="plan_changed", plan=body.plan, amount_cents=PLANS[body.plan]["price_cents"],
        description=f"Plan changed from {PLANS[old]['name']} to {PLANS[body.plan]['name']} (no payment processor configured; not charged)",
        idempotency_key=key, actor_user_id=t.user_id, created_at=utcnow()).on_conflict_do_nothing(index_elements=["idempotency_key"]))
    t.org.plan = body.plan
    audit(db, "billing.plan_changed", **t.audit_kwargs(), resource_type="organization", resource_id=t.org_id,
          details={"from": old, "to": body.plan})
    return {"ok": True, "plan": body.plan}
