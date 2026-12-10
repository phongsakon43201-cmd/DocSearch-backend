# 04: Connect storage lifecycle to Qdrant

**What to build:** Document lifecycle changes keep search visibility aligned with PostgreSQL while preserving existing storage API behavior when Qdrant is not configured.

**Blocked by:** 02: Search authorized document chunks with hybrid RRF; 03: Index document versions idempotently

**Status:** resolved

- [x] Storage upload calls the optional indexing adapter only for changed content and provides version metadata.
- [x] Soft-delete immediately hides every version of the document in Qdrant.
- [x] Existing storage quota/version tests pass with hooks absent.
- [x] API wiring permits optional Qdrant lifecycle configuration.

## Answer

`create_app` and `StorageService` accept an optional Qdrant adapter. Upload indexing and delete deactivation run through that adapter, while the existing PostgreSQL suite passes with default hook configuration. Live API tests confirm deleted documents disappear from Qdrant search immediately.
