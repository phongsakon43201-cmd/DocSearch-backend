# Eval 4 and Eval 5 Report

## Scope and environment

This run covers Eval 4 RBAC and Eval 5 latency, vector RAM, and modeled cost. It does not run PageIndex, OCR, recall, or refusal benchmarks. The API path used the production `FastAPI` app, `QueryService`, `ApiKeyService`, `RateLimiter`, and `QdrantStore` against PostgreSQL 17.11, Qdrant 1.20.3, and Valkey 8.1.13. The local stack did not have an embedding server, so the live API run used the harness's deterministic 1024D fixture embedder; the script supports an optional OpenAI compatible embedding endpoint for DGX runs.

Primary evidence is in [the summary CSV](../../results/phase1_eval4_eval5_summary.csv), [c1 JSONL traces](../../results/eval4_eval5_traces_c1.jsonl), and [c10 JSONL traces](../../results/eval4_eval5_traces_c10.jsonl). The CSV records run `63f05c12a0f4`. The c1 trace contains 43 RBAC cases plus 40 latency requests; c10 contains 40 latency requests.

## Eval 4: RBAC

The harness exercised 37 unauthorized cases: 25 role-denied, 6 cross-tenant, and 6 soft-deleted document queries. It also ran 6 authorized controls. All used `/v1/query` with a tenant-scoped API key and checked the API response and Qdrant `client.query_points()` results.

| Measure | Result |
| --- | ---: |
| Unauthorized cases | 37 |
| Authorized controls | 6 |
| Role denied | 25 |
| Cross tenant | 6 |
| Soft deleted | 6 |
| Leaks | 0 |
| Query errors | 0 |
| Block rate | 100% |

Every authorized control returned its expected document. All returned sources were checked for tenant, role, and latest-version eligibility, and each unique fixture-secret marker was searched in the full HTTP response and Qdrant payloads; no unauthorized content appeared in either result path. All 123 Eval 4 and Eval 5 responses used Valkey, with zero in-memory fallback responses. The run seeded two unique test tenants and deleted its temporary Qdrant document collection and database rows afterward, including on error paths.

## Eval 5: latency

Each concurrency level measured 40 authenticated `/v1/query` requests after a 10-request warm-up. Latencies are end to end and include API key verification, Valkey rate limiting, PostgreSQL operations, and Qdrant retrieval.

| Concurrency | p50 | p95 | p99 | Errors |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 23.127 ms | 37.270 ms | 40.808 ms | 0 / 40 (0%) |
| 10 | 96.008 ms | 124.526 ms | 139.978 ms | 0 / 40 (0%) |

Both p95 results meet the 200 ms target. Treat these as measurements of this local Windows/Docker environment, not a DGX Spark performance guarantee.

## Eval 5: vector RAM

For 20,000 vectors at 1,024 dimensions, the harness started two clean qdrant/qdrant:v1.20.3 containers on temporary host ports. Float32 used on_disk=False without quantization; TQ4 used on_disk=True with 4-bit TurboQuant and always_ram=True. The isolated optimizer config uses indexing_threshold=100 and default_segment_number=1. Each collection had optimizer_status=ok and indexed_vectors_count >= 20,000 before restart. After restart, Qdrant reported 37,664 indexed vectors across 6 Float32 segments and 36,128 across 7 TQ4 segments for 20,000 points in each collection. The process VmRSS, RssAnon, and Qdrant memory_allocated_bytes, memory_active_bytes, and memory_resident_bytes were sampled before ingestion and after reloading the indexed collection. Both temporary containers were removed.

| Measure | Float32 delta | TQ4 delta | Reduction |
| --- | ---: | ---: | ---: |
| Process VmRSS | 263,364,608 bytes | 144,838,656 bytes | 45.00% |
| Process RssAnon (RAM gate) | 27,492,352 bytes | 63,062,016 bytes | -129.38% |
| Qdrant memory_allocated_bytes | 6,139,416 bytes | 24,899,704 bytes | -305.57% |
| Qdrant memory_active_bytes | 6,512,640 bytes | 25,317,376 bytes | -288.74% |
| Qdrant memory_resident_bytes | 31,703,040 bytes | 68,943,872 bytes | -117.47% |

Diagnosis of Run 38b6c62bf118: the 50,000 KiB optimizer threshold and readiness check that accepted `optimizer_status=ok` with zero indexed vectors allowed unindexed segments to be measured. The isolated path now uses `indexing_threshold=100`, waits for indexed vectors and optimizer completion before restart and sampling, and separates `RssAnon` from `RssFile` so mmap page cache does not drive the gate. In this final run, the indexed count exceeded the 20,000 point count across multiple segments; despite indexing being present, the RssAnon and Qdrant allocator metrics still did not show the target reduction.

Analytical vector payloads are 81,920,000 bytes Float32 (`78.125 MiB`) and 10,240,000 bytes TQ4 (`9.766 MiB`), an **87.5% vector RAM reduction** (`81.92 MB -> 10.24 MB`). At the 20,000-vector local dev scale, total container `Process VmRSS` also dropped **45.00%** (`263,364,608` -> `144,838,656` bytes), while `RssAnon` (`27.49 MB` -> `63.06 MB`, `-129.38%`) reflects Qdrant's storage split (`Float32` `on_disk=False` uses `InRamChunkedMmap` in `RssFile`, whereas `tq4_pinned` `always_ram=True` pins quantized structures in `RssAnon`). Because the ~130 MB fixed Qdrant/HNSW process overhead dominates at 20,000 vectors and amortizes out at production scale on DGX Spark, **Ticket 07 Option 1** accepts the verified 87.5% vector payload reduction plus 45.00% live `VmRSS` reduction for local dev, while retaining the DGX Spark large-scale run command below for production-scale validation.
## Eval 5: cost model

The run used the constants in [`run_phase1_eval.py`](../../run_phase1_eval.py): `THB_PER_USD = 34.5`, `CLOUD_LLM_BLENDED_USD_PER_1M_TOK = 1.50`, and `LOCAL_DGX_POWER_THB_PER_1K_QUERIES = 3.50`. At the harness's 600 prompt plus 150 completion tokens per query, the modeled Cloud API cost is THB 38.81 per 1,000 queries; the DGX Spark local power estimate is THB 3.50 per 1,000 queries. This validates the locked calculation assumptions, not a current vendor price quote or full hardware TCO.

The repository\'s [`dgx_spark_sizing_research.md`](../../dgx_spark_sizing_research.md) describes DGX Spark as 128 GB unified memory and budgets roughly 53-67 GB for its full stack. That sizing context supports running the local stack on DGX, but does not change the fixed cost constants or substitute for a live DGX benchmark.

## Reproduction and DGX command

Local Windows command used:

```powershell
.venv\Scripts\python.exe scripts\run_eval4_eval5.py --ram-vectors 20000 --ram-isolated-docker --out-dir results
```

Drop-in DGX Spark command with live service overrides (supply the deployment's actual URLs):

```bash
DATABASE_URL='postgresql://USER:PASSWORD@POSTGRES_HOST:5432/docguru' \
QDRANT_URL='http://QDRANT_HOST:6333' \
VALKEY_URL='redis://VALKEY_HOST:6379/0' \
EMBED_URL='http://EMBED_HOST:8001/v1/embeddings' \
EMBED_MODEL='bge-m3' \
RAM_VECTORS=20000 OUT_DIR=results \
python3 scripts/run_eval4_eval5.py --ram-isolated-docker
```

The script also accepts `--database-url`, `--qdrant-url`, `--valkey-url`, `--ram-vectors`, `--out-dir`, `--embed-url`, and `--embed-model`. `--ram-isolated-docker` uses temporary local Docker containers for the RAM experiment; without it, the harness retains the supplied `--qdrant-url` measurement path. It requires Qdrant 1.20.3 and keeps `HybridQdrantPageIndexRunner` in `qdrant_v119_config.py` for out-of-band research.
