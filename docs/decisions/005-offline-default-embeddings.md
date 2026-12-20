# Decision 005: Offline hash embeddings by default, neural embeddings optional

The default embedder is a deterministic 768-dimension feature-hashing model (`hash-768`). OpenAI and OpenAI-compatible embedders are opt-in (`NEXUS_EMBEDDING_MODEL`). Each chunk records the model that embedded it, and search compares only vectors from the same model.

**Why:** the product must work with no AI provider configured (the "pluggable, no default" requirement), in tests and in air-gapped installs. Hybrid search (vector + full-text with rank fusion) keeps lexical recall strong even with the simple embedder.

**Cost:** weaker semantic matching (synonyms, paraphrase) until a neural embedder is configured. Switching models requires re-indexing documents, which is documented in `.env.example`.
