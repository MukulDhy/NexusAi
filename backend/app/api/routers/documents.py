"""Document upload, listing, status, retry/cancel, versions, source viewer and deletion."""

import uuid
from typing import Literal

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select

from app.api.deps import DB, Tenant, get_owned, require, TenantContext
from app.features import feature_gate
from app.api.errors import AppError, Conflict, NotFound
from app.config import get_settings
from app.models import Chunk, Document, Job
from app.security.rbac import Perm
from app.services import jobs, storage
from app.services.audit import audit
from app.services.documents import DuplicateDocument, create_document, delete_document
from app.services.plans import check_quota, current_usage, limits_for

router = APIRouter(prefix="/v1/documents", tags=["documents"], dependencies=[feature_gate("documents")])


class DocUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str | None = None
    access_roles: list[Literal["analyst", "viewer"]] | None = None


def doc_out(d: Document, job: Job | None = None) -> dict:
    return {
        "id": str(d.id), "title": d.title, "filename": d.filename, "mime": d.mime, "size_bytes": d.size_bytes,
        "status": d.status, "error": d.error, "version": d.version, "lineage_id": str(d.lineage_id),
        "is_current": d.is_current, "page_count": d.page_count, "chunk_count": d.chunk_count,
        "access_roles": d.access_roles, "kind": (d.meta or {}).get("kind"),
        "job_id": str(d.job_id) if d.job_id else None,
        "progress": job.progress if job else None, "progress_message": job.progress_message if job else "",
        "created_at": d.created_at.isoformat(), "indexed_at": d.indexed_at.isoformat() if d.indexed_at else None,
    }


def _visible_query(t: Tenant):
    q = select(Document).where(Document.org_id == t.org_id)
    if t.role not in ("owner", "admin"):
        q = q.where(Document.access_roles.contains([t.role]))
    return q


def _get_visible(db, t: Tenant, doc_id: uuid.UUID) -> Document:
    d = get_owned(db, Document, doc_id, t)
    if not t.can_access_source(d.access_roles):
        raise NotFound("Not found.")
    return d


@router.get("")
def list_documents(db: DB, t: TenantContext = require(Perm.VIEW), q: str | None = None, include_old_versions: bool = False):
    query = _visible_query(t)
    if not include_old_versions:
        query = query.where(Document.is_current)
    if q:
        query = query.where(or_(Document.title.ilike(f"%{q}%"), Document.filename.ilike(f"%{q}%")))
    docs = db.scalars(query.order_by(Document.created_at.desc()).limit(500)).all()
    job_ids = [d.job_id for d in docs if d.job_id]
    jmap = {j.id: j for j in db.scalars(select(Job).where(Job.id.in_(job_ids)))} if job_ids else {}
    usage, limits = current_usage(db, t.org), limits_for(t.org)
    return {"documents": [doc_out(d, jmap.get(d.job_id)) for d in docs],
            "storage": {"used_mb": usage["storage_mb"], "limit_mb": limits["storage_mb"]}}


async def _read_upload(file: UploadFile) -> bytes:
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise AppError(f"File is larger than {get_settings().max_upload_mb} MB.", code="file_too_large", status=413)
    if not data:
        raise AppError("The file is empty.", code="empty_file", status=422)
    return data


@router.post("", status_code=201)
async def upload(db: DB, file: UploadFile = File(...), title: str | None = Form(None),
                 t: TenantContext = require(Perm.DOCUMENTS_MANAGE)):
    data = await _read_upload(file)
    check_quota(db, t.org, "storage_mb", len(data) / 1_000_000)
    try:
        d = create_document(db, t.org_id, t.user_id, file.filename or "upload", file.content_type or "", data, title=title)
    except DuplicateDocument as e:
        raise Conflict(f"This file was already uploaded as '{e.existing.title}'.", details=[{"document_id": str(e.existing.id)}])
    except ValueError as e:
        raise AppError(str(e), code="unsupported_file", status=415)
    audit(db, "document.uploaded", **t.audit_kwargs(), resource_type="document", resource_id=d.id,
          details={"filename": d.filename, "size": d.size_bytes, "sha256": d.sha256})
    return doc_out(d)


@router.post("/{doc_id}/replace", status_code=201)
async def replace(doc_id: uuid.UUID, db: DB, file: UploadFile = File(...), t: TenantContext = require(Perm.DOCUMENTS_MANAGE)):
    old = get_owned(db, Document, doc_id, t)
    data = await _read_upload(file)
    check_quota(db, t.org, "storage_mb", len(data) / 1_000_000)
    try:
        d = create_document(db, t.org_id, t.user_id, file.filename or old.filename, file.content_type or "", data, replaces=old)
    except DuplicateDocument:
        raise Conflict("This exact file is already the current version.")
    except ValueError as e:
        raise AppError(str(e), code="unsupported_file", status=415)
    audit(db, "document.replaced", **t.audit_kwargs(), resource_type="document", resource_id=d.id,
          details={"previous": str(old.id), "version": d.version})
    return doc_out(d)


@router.get("/{doc_id}")
def get_document(doc_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    d = _get_visible(db, t, doc_id)
    versions = db.scalars(select(Document).where(Document.lineage_id == d.lineage_id, Document.org_id == t.org_id)
                          .order_by(Document.version.desc())).all()
    return {**doc_out(d, db.get(Job, d.job_id) if d.job_id else None),
            "versions": [{"id": str(v.id), "version": v.version, "status": v.status, "is_current": v.is_current,
                          "created_at": v.created_at.isoformat()} for v in versions]}


@router.get("/{doc_id}/content")
def document_content(doc_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    """Source viewer: indexed passages with page/section, used to open citations."""
    d = _get_visible(db, t, doc_id)
    chunks = db.scalars(select(Chunk).where(Chunk.document_id == d.id).order_by(Chunk.ordinal)).all()
    return {"document": doc_out(d), "chunks": [{"id": str(c.id), "ordinal": c.ordinal, "page": c.page, "section": c.section,
                                                 "kind": c.kind, "text": c.text} for c in chunks]}


@router.get("/{doc_id}/download")
def download(doc_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    d = _get_visible(db, t, doc_id)
    audit(db, "document.downloaded", **t.audit_kwargs(), resource_type="document", resource_id=d.id)
    safe_name = "".join(ch for ch in d.filename if (ch.isascii() and ch.isalnum()) or ch in "._- ") or "document"
    return Response(storage.get(d.storage_key), media_type=d.mime or "application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{safe_name}"',
                             "X-Content-Type-Options": "nosniff"})


@router.patch("/{doc_id}")
def update_document(doc_id: uuid.UUID, body: DocUpdate, db: DB, t: TenantContext = require(Perm.DOCUMENTS_MANAGE)):
    d = get_owned(db, Document, doc_id, t)
    if body.title:
        d.title = body.title[:300]
    if body.access_roles is not None:
        d.access_roles = body.access_roles  # takes effect on the very next retrieval (filtered in SQL)
        audit(db, "document.permissions_changed", **t.audit_kwargs(), resource_type="document", resource_id=d.id,
              details={"access_roles": body.access_roles})
    return doc_out(d)


@router.post("/{doc_id}/retry")
def retry(doc_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.DOCUMENTS_MANAGE)):
    d = get_owned(db, Document, doc_id, t)
    if d.status not in ("failed", "cancelled"):
        raise AppError("Only failed or cancelled documents can be retried.", code="invalid_state", status=409)
    attempt = (d.meta or {}).get("attempt", 1) + 1
    d.meta = {**(d.meta or {}), "attempt": attempt}
    job = jobs.enqueue(db, t.org_id, "ingest_document", {"document_id": str(d.id)}, title=f"Index {d.title}",
                       created_by=t.user_id, idempotency_key=f"ingest:{d.id}:{attempt}")
    d.job_id, d.status, d.error = job.id, "queued", None
    return doc_out(d, job)


@router.post("/{doc_id}/cancel")
def cancel(doc_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.DOCUMENTS_MANAGE)):
    d = get_owned(db, Document, doc_id, t)
    job = db.get(Job, d.job_id) if d.job_id else None
    if not job or job.status not in ("queued", "running"):
        raise AppError("This document is not being processed.", code="invalid_state", status=409)
    job.cancel_requested = True
    if job.status == "queued":
        job.status = "cancelled"
        d.status = "cancelled"
    return doc_out(d, job)


@router.delete("/{doc_id}")
def remove(doc_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.DOCUMENTS_MANAGE)):
    d = get_owned(db, Document, doc_id, t)
    audit(db, "document.deleted", **t.audit_kwargs(), resource_type="document", resource_id=d.id, details={"title": d.title})
    delete_document(db, d)
    return {"ok": True}
