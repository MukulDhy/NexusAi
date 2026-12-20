"""Permission-aware hybrid retrieval over document chunks.

vector similarity (pgvector cosine) + full-text (Postgres tsvector) fused with Reciprocal
Rank Fusion. Filtering happens in SQL *before* ranking: only chunks of the caller's org,
of current, indexed documents the caller's role may read. Deleting or revoking a document
removes it from the next query immediately (no cache to invalidate).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai.embeddings import get_embedder


@dataclass
class Hit:
    chunk_id: str
    document_id: str
    document_title: str
    page: int | None
    section: str
    text: str
    score: float
    vector_rank: int | None = None
    keyword_rank: int | None = None


_ACL = """
  d.org_id = :org AND d.is_current AND d.status = 'indexed'
  AND (:privileged OR d.access_roles ? :role)
  AND (CAST(:doc_ids AS uuid[]) IS NULL OR d.id = ANY(CAST(:doc_ids AS uuid[])))
"""


def hybrid_search(
    db: Session,
    org_id: uuid.UUID,
    role: str,
    query: str,
    *,
    k: int = 8,
    document_ids: list[uuid.UUID] | None = None,
    candidates: int = 30,
) -> list[Hit]:
    if not query.strip():
        return []
    emb = get_embedder()
    qvec = emb.embed([query])[0]
    params = {
        "org": org_id, "role": role, "privileged": role in ("owner", "admin"),
        "doc_ids": [str(d) for d in document_ids] if document_ids else None,
        "n": candidates, "model": emb.name, "q": query,
        "vec": "[" + ",".join(f"{x:.6f}" for x in qvec) + "]",
    }
    vec_rows = db.execute(text(f"""
        SELECT c.id, 1 - (c.embedding <=> CAST(:vec AS vector)) AS sim
        FROM chunks c JOIN documents d ON d.id = c.document_id
        WHERE {_ACL} AND c.embedding_model = :model
        ORDER BY c.embedding <=> CAST(:vec AS vector)
        LIMIT :n
    """), params).all()
    kw_rows = db.execute(text(f"""
        WITH q AS (
          SELECT CASE WHEN plainto_tsquery('english', :q)::text = '' THEN NULL
                      ELSE replace(plainto_tsquery('english', :q)::text, '&', '|')::tsquery END AS tsq
        )
        SELECT c.id, ts_rank_cd(c.tsv, q.tsq) AS rank
        FROM chunks c JOIN documents d ON d.id = c.document_id, q
        WHERE {_ACL} AND q.tsq IS NOT NULL AND c.tsv @@ q.tsq
        ORDER BY rank DESC
        LIMIT :n
    """), params).all()

    fused: dict[str, dict] = {}
    for rank, (cid, sim) in enumerate(vec_rows, 1):
        fused.setdefault(str(cid), {"score": 0.0})
        fused[str(cid)]["score"] += 1 / (60 + rank)
        fused[str(cid)]["vr"] = rank
        fused[str(cid)]["sim"] = float(sim or 0)
    for rank, (cid, _r) in enumerate(kw_rows, 1):
        fused.setdefault(str(cid), {"score": 0.0})
        fused[str(cid)]["score"] += 1 / (60 + rank)
        fused[str(cid)]["kr"] = rank
    top = sorted(fused.items(), key=lambda kv: kv[1]["score"], reverse=True)[:k]
    if not top:
        return []
    rows = db.execute(text("""
        SELECT c.id, c.document_id, d.title, c.page, c.section, c.text
        FROM chunks c JOIN documents d ON d.id = c.document_id WHERE c.id = ANY(CAST(:ids AS uuid[]))
    """), {"ids": [cid for cid, _ in top]}).all()
    by_id = {str(r[0]): r for r in rows}
    hits = []
    for cid, meta in top:
        r = by_id.get(cid)
        if r:
            hits.append(Hit(cid, str(r[1]), r[2], r[3], r[4] or "", r[5], round(meta["score"], 5),
                            meta.get("vr"), meta.get("kr")))
    return hits
