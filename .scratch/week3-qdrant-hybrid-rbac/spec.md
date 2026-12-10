## Problem Statement

Documents need a searchable representation that supports hybrid retrieval while enforcing tenant, role, version, and optional path restrictions at the database query itself. Upload retries and version changes must not create duplicates or make the current document disappear if indexing fails.

## Solution

Provide a `docsearch_prod` VectorCollection with dense and BM25 IDF named vectors, the production `tq4_pinned` QuantizationTier, required payload indexes, and a Qdrant module for indexing and querying authorized DocumentChunks. Connect optional indexing and soft-delete hooks to the PostgreSQL document lifecycle.

## User Stories

1. As a search user, I want dense and sparse evidence combined, so that retrieval benefits from semantic and lexical matches.
2. As a tenant, I want every result constrained to my tenant, so that other tenants' documents never leak into my search.
3. As a document owner, I want only latest document versions searchable, so that superseded content is hidden.
4. As a document owner, I want document access limited by roles, so that restricted chunks remain private.
5. As a user searching a folder, I want to constrain results by path prefix, so that the search stays within the intended scope.
6. As an operator, I want unchanged upload retries to avoid repeated indexing, so that retries are idempotent.
7. As a document owner, I want a new version indexed before older versions are deprecated, so that a failed write leaves the old version visible.
8. As a document owner, I want soft-deleted content removed from search immediately, so that deletion takes effect at once.
9. As an operator, I want full-precision vectors retained for rescoring, so that quantized search preserves retrieval quality.

## Implementation Decisions

- The VectorCollection is named `docsearch_prod` and uses dense vectors plus a named sparse `bm25` vector with IDF modification.
- The dense vector uses the production `tq4_pinned` QuantizationTier: float32 originals on disk, 4-bit TurboQuant in RAM, rescoring enabled, and oversampling 2.0. `turbo4_disk` remains a Week 7 Eval #5 benchmark variant.
- HNSW uses `payload_m=16` and `m=0`; `tenant_id` is indexed as the tenant key.
- Ten payload indexes cover `tenant_id`, `doc_id`, `content_hash`, `version`, `is_latest`, `allowed_roles`, `file_path` with prefix support, `page_number`, `chunk_text` with lowercase whitespace tokenization, and `pageindex_doc_id`.
- Searches use `client.query_points()` only. Every dense and hybrid prefetch applies a RoleAccessFilter requiring tenant equality, `is_latest=true`, and intersection with `effective_roles = ["public", *user_roles]`; an optional file path prefix further restricts results. Hybrid retrieval fuses dense and sparse prefetches using RRF.
- Chunk identifiers are UUIDv5 values derived from tenant, document, version, and chunk index. Unchanged current content skips upsert. A new version is upserted as latest before versions lower than it are marked non-latest. A PostgreSQL soft-delete marks all versions non-latest.
- `RouteAffinity` is represented as the `X-Qdrant-Route-Affinity` request header keyed by the caller's user or session identity.
- The Qdrant module is an optional adapter to the storage lifecycle; deployments supply the chunking/embedding integration, and existing storage behavior remains usable when it is absent.

## Testing Decisions

- Tests observe behavior through the StorageService/API and QdrantClient interfaces, using local Qdrant v1.20.3 and PostgreSQL rather than implementation internals.
- Exercise collection creation and its stored configuration/indexes, unchanged retry behavior, new-version visibility, tenant and role isolation, path-prefix filtering, and immediate soft-delete visibility.
- Existing prior art is the PostgreSQL API integration suite for versioning, quota, duplicate uploads, and soft-delete.

## Out of Scope

- Building a production embedding model or document chunking pipeline.
- Replacing the existing PostgreSQL document/version/quota model.
- Adding any AGPL software, Dify, or modified/forked pypff code.

## Further Notes

- Live verification against Qdrant v1.20.3 confirmed the production REST collection representation: named dense vector size 1024, cosine distance, `on_disk: true`; top-level `quantization_config.turbo` with `bits: bits4` and `always_ram: true`; sparse `bm25` with `modifier: idf`; and HNSW `payload_m: 16`, `m: 0`. All ten indexes were accepted, including `tenant_id` keyword `is_tenant: true`, `file_path` keyword `prefix: true`, and `chunk_text` whitespace tokenizer with lowercase enabled.
- The qdrant-client 1.20.0 typed schema also successfully created and queried the same collection shape with TurboQuant configured on the dense named vector. Prefix matching uses the client's `MatchPrefix(prefix=...)` model.
- Use the approved commercial dependency policy; the optional qdrant-client dependency is already present in the approved requirements.
