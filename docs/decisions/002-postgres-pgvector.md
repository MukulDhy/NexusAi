# Decision 002: Use PostgreSQL with pgvector for vectors, jobs and app data

Store document chunks, embeddings and full-text indexes in the application PostgreSQL database (pgvector + `tsvector`) instead of a separate vector database such as Qdrant. Run the background job queue on the same database with `SELECT … FOR UPDATE SKIP LOCKED` instead of Redis or Celery.

**Why:** one stateful dependency to run, back up and secure. Tenant and ACL filters apply in the same SQL statement as the vector search, so isolation can't drift between two stores. Jobs commit atomically with the rows they create. Our scale (thousands of documents per workspace) is well within pgvector's range.

**Cost:** vector search shares resources with transactional load, and very large corpora would need HNSW tuning or partitioning. Revisit if retrieval latency or corpus size outgrows a single Postgres instance. The retrieval module is the only code that would change.
