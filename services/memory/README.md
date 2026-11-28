# Memory

Planned provenance-aware memory service. Memory classes: working, episodic, semantic, procedural and preferences. Each record must carry source, timestamp, confidence, retention class and access policy. Retrieval must distinguish model-generated hypotheses from verified facts. PostgreSQL/pgvector is a candidate backend; migrations and deletion/export semantics are required before production use.
