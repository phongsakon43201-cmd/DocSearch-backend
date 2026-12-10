# 01: Create the production Qdrant collection

**What to build:** Operators can initialize the searchable collection with the agreed vector layout and indexes, ready for authorized retrieval.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] The named dense and BM25 IDF vectors, `tq4_pinned` quantization, and HNSW settings are accepted by Qdrant v1.20.3.
- [x] All ten payload indexes exist, including tenant and prefix indexes.
- [x] The configured collection can be inspected and verified after initialization.

## Answer

Live Qdrant v1.20.3 created and inspected `docsearch_prod`: 1024-dimensional cosine dense vectors on disk, 4-bit TurboQuant always in RAM, BM25 IDF sparse vectors, HNSW `payload_m=16`/`m=0`, and all ten payload indexes. The raw REST `quantization_config.turbo` shape and prefix index were separately accepted; `qdrant_v119_config.py` now emits the verified `bits4` schema.
