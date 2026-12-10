# Week 7: Live RBAC and performance/cost evaluation

Type: task
Status: blocked
Blocked by: 06

## Scope

Run `run_phase1_eval.py --mode live` at concurrency 1 and 10 for RBAC and speed/storage/cost evaluation. Compare the standard path with `HybridQdrantPageIndexRunner` on documents longer than 50 pages, and export `phase1_benchmark_summary.csv` plus per-query traces.

Confirm access to live Qdrant, vLLM/DGX Spark endpoints, test tenants, and evaluation data before running. Target 100% RBAC block rate with zero leakage, p95 retrieval latency at or below 200ms, and at least 75% RAM reduction. PageIndex is viable only if recall improves by at least 5 percentage points while p95 stays at or below 5 seconds. Record measured results; investigate KPI failures.
