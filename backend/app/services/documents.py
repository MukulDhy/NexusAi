"""Document lifecycle: upload (with duplicate detection and versioning), ingestion job,
deletion. Ingestion runs in the background worker."""

from __future__ import annotations

import hashlib
import uuid

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.ai.embeddings import get_embedder
from app.db import session_scope
from app.ingestion.chunker import chunk_segments
from app.ingestion.parsers import ParseError, detect_kind, parse
from app.models import Chunk, Document, utcnow
from app.services import jobs, storage


class DuplicateDocument(Exception):
    def __init__(self, existing: Document):
        self.existing = existing


def create_document(
    db: Session, org_id: uuid.UUID, user_id: uuid.UUID, filename: str, mime: str, data: bytes, *,
    title: str | None = None, replaces: Document | None = None, access_roles: list[str] | None = None,
) -> Document:
    kind = detect_kind(filename, mime)
    if not kind:
        raise ValueError("Unsupported file type. Upload PDF, DOCX, TXT, MD, CSV or XLSX.")
    sha = hashlib.sha256(data).hexdigest()
    dup = db.scalar(select(Document).where(Document.org_id == org_id, Document.sha256 == sha, Document.is_current))
    if dup and (not replaces or dup.id != replaces.id):
        raise DuplicateDocument(dup)
    key = storage.put(org_id, data, "." + filename.rsplit(".", 1)[-1] if "." in filename else "")
    doc = Document(
        org_id=org_id, title=(title or filename.rsplit(".", 1)[0]).strip()[:300] or filename, filename=filename[:300],
        mime=mime or "application/octet-stream", size_bytes=len(data), sha256=sha, storage_key=key,
        status="queued", created_by=user_id, meta={"kind": kind},
        access_roles=access_roles if access_roles is not None else ["analyst", "viewer"],
    )
    if replaces:
        doc.lineage_id, doc.version = replaces.lineage_id, replaces.version + 1
        doc.access_roles = replaces.access_roles if access_roles is None else access_roles
        doc.title = title or replaces.title
    db.add(doc)
    db.flush()
    job = jobs.enqueue(db, org_id, "ingest_document", {"document_id": str(doc.id)},
                       title=f"Index {doc.title}", created_by=user_id, idempotency_key=f"ingest:{doc.id}:1")
    doc.job_id = job.id
    return doc


def delete_document(db: Session, doc: Document) -> None:
    # Chunks are deleted in the same transaction: retrieval stops seeing them at commit.
    db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
    was_current, lineage, doc_id, key = doc.is_current, doc.lineage_id, doc.id, doc.storage_key
    db.delete(doc)
    db.flush()
    if was_current:
        # Deleting the current version must not leave the lineage without a searchable version.
        prev = db.scalar(select(Document).where(Document.lineage_id == lineage, Document.id != doc_id,
                                                Document.status == "indexed").order_by(Document.version.desc()).limit(1))
        if prev:
            prev.is_current = True
    storage.delete(key)


@jobs.handler("ingest_document")
def ingest_document(ctx: jobs.JobContext) -> dict:
    doc_id = uuid.UUID(ctx.payload["document_id"])
    with session_scope() as db:
        doc = db.get(Document, doc_id)
        if not doc or doc.org_id != ctx.org_id:
            return {"skipped": "document deleted"}
        doc.status, doc.error = "processing", None
        key, kind = doc.storage_key, doc.meta.get("kind")
    try:
        ctx.progress(5, "Extracting text")
        segments, pages = parse(kind, storage.get(key))
        drafts = chunk_segments(segments)
        if not drafts:
            raise ParseError("No text content was found in the document.")
        ctx.progress(30, f"Embedding {len(drafts)} passages")
        emb = get_embedder()
        vectors: list[list[float]] = []
        for i in range(0, len(drafts), 64):
            ctx.check_cancel()
            vectors += emb.embed([f"{d.section}\n{d.text}" for d in drafts[i:i + 64]])
            ctx.progress(30 + int(60 * min(1, (i + 64) / len(drafts))), "Embedding passages")
        with session_scope() as db:
            doc = db.get(Document, doc_id)
            if not doc:
                return {"skipped": "document deleted during processing"}
            db.execute(delete(Chunk).where(Chunk.document_id == doc_id))
            for i, (d, v) in enumerate(zip(drafts, vectors)):
                db.add(Chunk(org_id=doc.org_id, document_id=doc.id, ordinal=i, text=d.text, page=d.page,
                             section=d.section[:300], kind=d.kind, embedding=v, embedding_model=emb.name))
            doc.status, doc.page_count, doc.chunk_count, doc.indexed_at = "indexed", pages, len(drafts), utcnow()
            # Versioning: the new version becomes current only once it is searchable.
            db.execute(update(Document).where(Document.lineage_id == doc.lineage_id, Document.id != doc.id)
                       .values(is_current=False))
        return {"chunks": len(drafts), "pages": pages}
    except jobs.JobCancelled:
        with session_scope() as db:
            doc = db.get(Document, doc_id)
            if doc:
                doc.status = "cancelled"
        raise
    except ParseError as e:
        with session_scope() as db:
            doc = db.get(Document, doc_id)
            if doc:
                doc.status, doc.error = "failed", str(e)
        raise ValueError(str(e)) from None
    except Exception:
        with session_scope() as db:
            doc = db.get(Document, doc_id)
            if doc:
                doc.status, doc.error = "failed", "Processing failed. Retry, or upload the file again."
        raise
