"""Subscription plans and quota enforcement.

Quotas are checked *before* expensive work starts (QuotaExceeded -> HTTP 429).
Usage is recorded with idempotency keys so retries never double count or double charge.
Payment collection is not wired to a processor: plan changes are recorded as billing
events; connect Stripe (or similar) in services/billing_provider.py for real charges.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.errors import QuotaExceeded
from app.models import Automation, Connection, Document, Invitation, Membership, Organization, UsageEvent

PLANS: dict[str, dict] = {
    "free": {
        "name": "Free", "price_cents": 0,
        "limits": {"members": 3, "connections": 10, "storage_mb": 50, "ai_requests": 300,
                   "reports": 10, "automations": 0, "research": 10, "monthly_budget_usd": 5},
    },
    "team": {
        "name": "Team", "price_cents": 4900,
        "limits": {"members": 15, "connections": 25, "storage_mb": 2000, "ai_requests": 5000,
                   "reports": 200, "automations": 10, "research": 200, "monthly_budget_usd": 100},
    },
    "business": {
        "name": "Business", "price_cents": 19900,
        "limits": {"members": 100, "connections": 100, "storage_mb": 20000, "ai_requests": 50000,
                   "reports": 2000, "automations": 100, "research": 2000, "monthly_budget_usd": 1000},
    },
}


def month_start() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def limits_for(org: Organization) -> dict:
    limits = dict(PLANS.get(org.plan, PLANS["free"])["limits"])
    budget = (org.settings or {}).get("ai", {}).get("monthly_budget_usd")
    if budget is not None:  # org admins can only lower the budget below the plan ceiling
        limits["monthly_budget_usd"] = min(float(budget), limits["monthly_budget_usd"])
    return limits


def monthly_usage(db: Session, org_id: uuid.UUID, metric: str) -> float:
    return float(
        db.scalar(
            select(func.coalesce(func.sum(UsageEvent.quantity), 0)).where(
                UsageEvent.org_id == org_id, UsageEvent.metric == metric, UsageEvent.created_at >= month_start()
            )
        )
    )


def monthly_cost(db: Session, org_id: uuid.UUID) -> float:
    return float(
        db.scalar(
            select(func.coalesce(func.sum(UsageEvent.cost_usd), 0)).where(
                UsageEvent.org_id == org_id, UsageEvent.created_at >= month_start()
            )
        )
    )


def current_usage(db: Session, org: Organization) -> dict:
    storage = db.scalar(
        select(func.coalesce(func.sum(Document.size_bytes), 0)).where(Document.org_id == org.id)
    )
    return {
        "members": db.scalar(select(func.count()).where(Membership.org_id == org.id)) + db.scalar(
            select(func.count()).where(Invitation.org_id == org.id, Invitation.accepted_at.is_(None),
                                       Invitation.revoked_at.is_(None), Invitation.expires_at > func.now())),
        "connections": db.scalar(
            select(func.count()).where(Connection.org_id == org.id, Connection.is_demo.is_(False))
        ),
        "storage_mb": round(float(storage) / 1_000_000, 2),
        "ai_requests": monthly_usage(db, org.id, "ai_request"),
        "reports": monthly_usage(db, org.id, "report"),
        "research": monthly_usage(db, org.id, "research"),
        "automations": db.scalar(
            select(func.count()).where(Automation.org_id == org.id, Automation.status == "active")
        ),
        "monthly_budget_usd": round(monthly_cost(db, org.id), 4),
    }


def check_quota(db: Session, org: Organization, metric: str, add: float = 1) -> None:
    limits = limits_for(org)
    usage = current_usage(db, org)
    if metric in limits and usage[metric] + add > limits[metric]:
        raise QuotaExceeded(
            f"Your {PLANS.get(org.plan, PLANS['free'])['name']} plan limit for {metric.replace('_', ' ')} "
            f"has been reached ({limits[metric]}). Upgrade the plan or wait for the next cycle."
        )
    if metric in ("ai_request", "ai_requests", "report", "reports", "research"):
        if usage["monthly_budget_usd"] >= limits["monthly_budget_usd"]:
            raise QuotaExceeded("The workspace's monthly AI budget has been reached.")


def record_usage(
    db: Session, org_id: uuid.UUID, metric: str, quantity: float = 1, cost_usd: float = 0.0, key: str | None = None
) -> None:
    stmt = insert(UsageEvent).values(org_id=org_id, metric=metric, quantity=quantity, cost_usd=cost_usd,
                                     idempotency_key=key)
    if key:
        stmt = stmt.on_conflict_do_nothing(index_elements=["idempotency_key"])
    db.execute(stmt)
