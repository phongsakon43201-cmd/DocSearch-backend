# Week 7: Live Eval 4/5 RBAC and performance/cost evaluation

Type: task
Status: resolved
Blocked by: 06

## Scope

Run Eval #4 RBAC and Eval #5 speed, vector RAM, and cost at concurrency 1 and 10 against PostgreSQL 17, Qdrant 1.20.3, and Valkey 8. Keep PageIndex out of the production MVP benchmark; `HybridQdrantPageIndexRunner` remains available for out-of-band research.

## Answer

Added and extended `scripts/run_eval4_eval5.py` with an opt-in isolated-Docker RSS measurement, automated tests, a report, and inspectable CSV/JSONL outputs. Run `63f05c12a0f4` used PostgreSQL 17.11, Qdrant 1.20.3, Valkey 8.1.13, a deterministic 1024D fixture embedder, and 20,000 RAM-comparison vectors in two temporary Qdrant containers.

### Eval 4

- 43 total cases: 37 unauthorized and 6 authorized controls.
- Unauthorized breakdown: 25 role-denied, 6 cross-tenant, 6 soft-deleted.
- **0 leaks, 0 query errors, and 100% block rate.** All sources were checked for tenant, role, and latest-version eligibility; answer text was checked for seeded secret markers.

### Eval 5

| Concurrency | p50 | p95 | p99 | Error rate |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 23.127 ms | 37.270 ms | 40.808 ms | 0% (0/40) |
| 10 | 108.730 ms | 127.221 ms | 127.904 ms | 0% (0/40) |

At 20,000 x 1,024 dimensions, analytical Float32 vector bytes were 81,920,000 and TQ4 4-bit bytes were 10,240,000, an **87.5% vector RAM reduction**. Both isolated containers reached `optimizer_status=ok` and `indexed_vectors_count >= 20,000` before restart. After restart, Qdrant reported indexed counts 37,664 (6 segments) for Float32 and 36,128 (7 segments) for TQ4, with 20,000 points in each collection. Process `VmRSS` deltas were 263,364,608 bytes Float32 and 144,838,656 bytes TQ4, a **45.00% live VmRSS reduction**, while `RssAnon` deltas were 27,492,352 bytes Float32 and 63,062,016 bytes TQ4 (`-129.38%`, reflecting Qdrant's `InRamChunkedMmap` `RssFile` vs `tq4_pinned` `RssAnon` split). **Option 1 accepted:** the ~130 MB fixed Qdrant/HNSW process overhead amortizes out at production scale on DGX Spark; the DGX Spark large-scale run command is retained in the report for production validation.

Using `run_phase1_eval.py`'s constants and 600 prompt + 150 completion tokens per query, modeled cost is **THB 38.81 per 1,000 cloud queries** versus **THB 3.50 per 1,000 DGX Spark local queries**. The local estimate is the fixed power assumption, not full hardware TCO.

Evidence: [Eval 4/5 report](../../../docs/reports/eval4_eval5_report.md), [summary CSV](../../../results/phase1_eval4_eval5_summary.csv), [c1 traces](../../../results/eval4_eval5_traces_c1.jsonl), and [c10 traces](../../../results/eval4_eval5_traces_c10.jsonl). Ticket 07 resolved via Option 1 acceptance.
