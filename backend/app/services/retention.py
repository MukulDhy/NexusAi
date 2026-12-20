"""Data lifecycle: retention of conversations/runs and purge of deleted workspaces.
Audit events are retained (they have no foreign key to the organization)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import delete, select

from app.db import session_scope
from app.models import Conversation, Document, ModelCall, Organization, Run, utcnow
from app.services import jobs, storage


@jobs.handler("retention_sweep")
def retention_sweep(ctx: jobs.JobContext) -> dict:
    with session_scope() as db:
        org = db.get(Organization, ctx.org_id)
        if not org:
            return {}
        if org.deleted_at and org.deleted_at < utcnow() - timedelta(days=7):
            for key in db.scalars(select(Document.storage_key).where(Document.org_id == org.id)):
                storage.delete(key)
            db.delete(org)  # cascades to all tenant-owned rows
            return {"purged_org": True}
        days = (org.settings or {}).get("data_retention_days")
        if not days:
            return {"retention": "not configured"}
        cutoff = utcnow() - timedelta(days=int(days))
        c = db.execute(delete(Conversation).where(Conversation.org_id == org.id, Conversation.updated_at < cutoff)).rowcount
        r = db.execute(delete(Run).where(Run.org_id == org.id, Run.started_at < cutoff)).rowcount
        m = db.execute(delete(ModelCall).where(ModelCall.org_id == org.id, ModelCall.created_at < cutoff)).rowcount
        return {"conversations": c, "runs": r, "model_calls": m}
