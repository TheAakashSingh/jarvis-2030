# ADR 0006: Memory lifecycle, encryption and verified deletion

Status: accepted

## Decisions

- **Provenance.** Each record stores a bounded `provenance` map. The server stamps `origin`
  (`api`, `tool:memory.write`) and `actor` itself; clients may add other keys but cannot forge
  these two.
- **Retention is enforced.** `session`, `standard` and `long_term` map to configurable TTLs
  (`JARVIS_MEMORY_*_TTL_SECONDS`, 0 = keep). Reads filter on `expires_at` *and* a purge job
  physically deletes expired rows (at startup, every `JARVIS_MEMORY_PURGE_INTERVAL_SECONDS`,
  and on `POST /v1/memory/purge`). The search cache is bounded by the earliest expiry of its
  results, so an expired record is never served from cache.
- **Deletion spans all copies.** One transaction removes the primary row, the FTS5 index row
  and writes a content-free tombstone to `deletion_ledger`; the search cache is invalidated;
  `PRAGMA secure_delete` overwrites freed pages. `verify_deleted` (API, CLI) reports each
  location.
- **Restore cannot resurrect deleted data.** `jarvis-memory restore` verifies the SHA-256
  manifest and SQLite integrity, replays the *live* database's tombstones onto the restored
  copy, advances the id sequence past every used id, and swaps atomically. The previous file
  is deliberately not kept because it would still contain deleted content.
- **Encryption at rest for sensitive records.** AES-256-GCM field encryption with a key from
  `JARVIS_MEMORY_ENCRYPTION_KEY`. Sensitive records are never indexed, never returned in
  plaintext by search/export, and are revealed only through the admin-only, audited
  `GET /v1/memory/{id}/reveal`. With no key the write is refused (fail closed). The SQLAlchemy
  (PostgreSQL) store refuses sensitive writes: use the SQLite store until a KMS-backed design
  exists. Whole-database encryption (SQLCipher / disk encryption) remains an operator choice.
- **Semantic retrieval is gated.** `JARVIS_SEMANTIC_RETRIEVAL=true` only takes effect if the
  evaluation harness in `semantic.py` passes at startup (recall@3 >= 0.8 and zero leaks of
  sensitive, expired or deleted records). The shipped embedder is a deterministic hashing model;
  a neural embedder or pgvector must pass the same harness before replacing it.

## Consequences

- Backups contain whatever existed at backup time, including later-deleted records; protect
  and expire backup files like the database. Tombstones keep restores honest but are not a
  substitute for deleting old backups.
- Encryption key loss makes sensitive records unrecoverable. Key rotation is not implemented.
