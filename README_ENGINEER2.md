# DocSearch / DocGuru — Engineer 2 Starter Kit (v2 — Complete 8-Week Spec)

ชุดไฟล์ต้นแบบสมบูรณ์สำหรับ **Engineer 2 (Backend & Infra)** ตรงตามสเปก Qdrant v1.19+ (`docsearch_prod`) และแผนงาน 8 สัปดาห์

## รายการไฟล์ในชุดนี้ (8 ไฟล์)

1. `qdrant_v119_config.py` — `init_collection()` (10 Payload Indexes รวม `is_latest`, `file_path` prefix=True, `page_number`, `pageindex_doc_id`), `is_unchanged()`, `deprecate_old_versions()`, `search_with_rbac()`, `hybrid_search_rrf()`, `HybridQdrantPageIndexRunner` และ Header `X-Qdrant-Route-Affinity` (`user_id`/`session_id`)
2. `pst_extractor.py` — ตัวแตกอีเมลและไฟล์แนบ Outlook `.pst` ด้วย `pypff` (LGPL แยก library)
3. `storage_versioning_quota.py` — SHA-256 Content Hash, Versioning, คืนโควตา GB ทันทีเมื่อลบไฟล์, นับโควตาแบบ Query (Cloud / On-Prem Unlimited), API Key และ Export Chat CSV
4. `line_webhook_mcp_stub.py` — FastAPI Gateway พร้อม **Per-API-Key Rate Limiter**, LINE Webhook และ MCP Tool (`search_knowledge_base`) สำหรับ Voicebot, Event Stream และ PitchSmith
5. `docker-compose.yml` — Qdrant v1.19+ พร้อม **Memory/Resource Quotas**, Docling Serve และ vLLM
6. `run_phase1_eval.py` — รัน **Eval ข้อ 4 (RBAC 100%)** และ **Eval ข้อ 5 (p95 Latency + ต้นทุน/1,000 Queries)**
7. `dgx_spark_sizing_research.md` — ผลวิจัยการจัดสรร RAM 128 GB และ Memory Bandwidth 273 GB/s บน DGX Spark
8. `README_ENGINEER2.md` — คู่มือชุดนี้พร้อม Roadmap 8 สัปดาห์

## แผนงาน 8 สัปดาห์ (Engineer 2 Roadmap)

| สัปดาห์ | งานหลัก |
|---|---|
| **สัปดาห์ที่ 1** | License Audit (MIT/Apache 2.0/LGPL), เตรียม Qdrant v1.19+ และ DuckDB, พัฒนาตัวดึง `.pst` ด้วย `pypff` |
| **สัปดาห์ที่ 2** | ระบบ Content Hash & Versioning, Storage API และแก้บั๊กคืนโควตาพื้นที่ (GB) ทันทีเมื่อลบไฟล์ |
| **สัปดาห์ที่ 3** | ตั้งค่า Qdrant `docsearch_prod` (Hybrid BM25 Language-Neutral + Per-Tenant IDF + TQ4/Turbo4) และ RBAC Hard-Filter |
| **สัปดาห์ที่ 4** | เชื่อมท่อ Retrieval (Qdrant + DuckDB + Reranker) เข้า Local LLM, นับโควตาแบบ Query และ Log สนทนา |
| **สัปดาห์ที่ 5** | LINE Webhook Pipeline, ระบบจัดการ API Key และ Backend Export ประวัติสนทนา |
| **สัปดาห์ที่ 6** | เปิด REST API & MCP Server (Voicebot, Event Stream, PitchSmith) + Load Test และ Rate Limit |
| **สัปดาห์ที่ 7** | รัน Eval ข้อ 4 (RBAC บล็อก 100%) และ Eval ข้อ 5 (p95 Latency + ต้นทุน/1,000 Queries) |
| **สัปดาห์ที่ 8** | แพ็กเกจ On-Premise (Docker/Air-gapped) ทดสอบบน DGX Spark, สรุปสเปกขั้นต่ำ และยืนยันราคาขายจริง |

## ทดสอบทุกโมดูลทันที (--mock)

```bash
python3 qdrant_v119_config.py --mock
python3 pst_extractor.py --mock --out-dir ./tmp_pst
python3 storage_versioning_quota.py --mock
python3 line_webhook_mcp_stub.py --mock
```
