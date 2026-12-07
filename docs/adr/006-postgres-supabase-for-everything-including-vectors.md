# ADR-006: Postgres (Supabase) for everything, including vectors

- **Status:** Accepted
- **Date:** 2026-12-07
- **Source:** docs/system-design.md v0.2, section 11

- **Context.** We need relational data with strong consistency (bookings) and vector search for a small KB.
- **Decision.** One Postgres database with pgvector and full-text search.
- **Alternatives.** Pinecone / Qdrant / Weaviate as a separate vector DB.
- **Consequences.** ➕ One system to secure, back up, and query; joins between KB and clinic data; hybrid search in one SQL query; transactions. ➖ At millions of vectors a dedicated vector DB may be faster. We'll have hundreds. **Revisit at 1M+ chunks.**
