# DocSearch Engineer 2 — AI Agent Playbook (8-Week Workflow)

คู่มือและชุด Prompt พร้อมใช้งานสำหรับสั่งงาน **AI Agent** ตามแผนงาน 8 สัปดาห์ของ **Engineer 2 (Backend & Infra)** โดยใช้ Workflow **`/goal` + `/plan` + `/grill-me`** ผสานกับชุดสกิล **Matt Pocock (Idea → Ship)**

## 1. โครงสร้างการทำงานหลัก (Master Workflow & Model Delegation)

- **การแบ่งบทบาทโมเดลบน Antigravity**
  - **Lead Orchestrator — `hydrogen` (medium effort)**: คุม `/goal`, `/plan`, `/grill-me`, `/grill-with-docs`, `/to-spec`, `/to-tickets`, `/pr`, `/retro`, `/handoff`
  - **Worker Subagent — `6 luna` (high effort)**: รับงานลงมือเขียนโค้ด, `/implement`, `/implement-spec`, `/tdd`, `/code-review`, `/diagnosing-bugs`
- **กฎรูปแบบคำสั่งใน Prompt**
  - **Antigravity**: ใช้รูปแบบ slash command (`/skill-name`) โดยไม่ใส่ backticks ครอบชื่อสกิลหรือโค้ดในตัว Prompt
  - **GPT (Orca / Codex)**: สลับ `/skill-name` เป็น `$mattpocock-skills:skill-name` (เช่น `$ask-matt`, `$mattpocock-skills:implement-spec`, `$mattpocock-skills:tdd`, `$mattpocock-skills:code-review`)
- **ข้อกำหนดด้าน License เชิงพาณิชย์ (Commercial Boundary)**
  - ใช้ไลบรารีและ Weights กลุ่ม **MIT / Apache 2.0** เป็นหลัก
  - ใช้ `pypff` (`libpff`) เป็นไลบรารีภายนอกตามเงื่อนไข **LGPL** โดยไม่แก้ไขซอร์สโค้ดภายใน
  - ห้ามนำเครื่องมือติดข้อจำกัด AGPL (`MinerU`, `PyMuPDF`, `Marker`) หรือ `Dify` เข้าสู่ Production Stack

## 2. ตารางสรุปสกิลรายสัปดาห์ (8-Week Skill Mapping)

| สัปดาห์ | เป้าหมายหลัก | ชุดสกิล Matt Pocock ที่ใช้ร่วมกับ `/goal` `/plan` `/grill-me` |
| :--- | :--- | :--- |
| **W1** | Environment, Docker GPU, `.pst` extractor | `/setup-matt-pocock-skills` → `/wayfinder` → `/implement` → `/wizard` |
| **W2** | PostgreSQL Storage, SHA-256, Quota Refund | `/grill-with-docs` → `/domain-modeling` → `/to-spec` → `/to-tickets` → `/tdd` → `/implement-spec` |
| **W3** | Qdrant `docsearch_prod` (10 Indexes) & RBAC | `/grill-with-docs` → `/to-spec` → `/to-tickets` → `/tdd` → `/implement-spec` → `/codebase-design` |
| **W4** | `/v1/query`, Affinity, DuckDB, Metering, CSV | `/grill-me` → `/to-spec` → `/to-tickets` → `/tdd` → `/implement-spec` |
| **W5** | LINE Webhook OCR + ใบเสร็จซ้ำ & API Key CRUD | `/grill-me` → `/prototype` → `/to-spec` → `/to-tickets` → `/tdd` → `/implement-spec` |
| **W6** | MCP Server, Redis Rate Limiter, Load Test | `/grill-me` → `/codebase-design` → `/to-spec` → `/to-tickets` → `/implement-spec` → `/diagnosing-bugs` |
| **W7** | Live Eval #4 (RBAC) & #5 (Speed/Cost/PageIndex) | `/grill-me` → `/research` → `/implement` → `/diagnosing-bugs` → `/retro` |
| **W8** | Air-gapped DGX Spark Bundle & Maintenance Cron | `/grill-with-docs` → `/to-spec` → `/to-tickets` → `/implement` → `/wizard` → `/retro` → `/handoff` |

## 3. ชุด Prompt รายสัปดาห์ (Copy-Paste Ready)

### สัปดาห์ที่ 1: เตรียม Environment, Docker GPU และแตก `.pst`
**สรุปภาษาไทย**: ตั้งค่าระบบสกิลของ Matt และกางแผนที่ 8 สัปดาห์ด้วย `/wayfinder` ก่อน จากนั้นให้ Agent แตกไฟล์ `docguru_engineer2_kit.zip` ติดตั้งไลบรารี รัน `--mock` ตรวจครบทุกโมดูล เปิด stack บน Docker (`--profile gpu`, Qdrant Memory Limit 16G, Docling, vLLM) และทำสคริปต์แตก `.pst` ด้วย `pypff` พร้อมสร้าง `/wizard` สำหรับขั้นตอนที่คนต้องทำบนเครื่อง

```text
/setup-matt-pocock-skills /wayfinder /goal /plan /grill-me
Lead Orchestrator: hydrogen (medium effort). Delegate setup scripting and verification to Worker Subagent: 6 luna (high effort).

Goal: Bootstrap the DocSearch Engineer 2 workspace from docguru_engineer2_kit.zip, verify all modules in mock mode, bring up the GPU Docker stack (Qdrant v1.19+ with 16G memory limit, Docling, vLLM), and implement/run the pypff PST email and attachment extractor.

Constraints:
- Commercial license rule: MIT or Apache 2.0 core only. Use pypff (libpff) strictly as an unmodified external LGPL library. Never introduce AGPL tools (MinerU, PyMuPDF) or Dify.
- Map all 8 weeks of Engineer 2 milestones into Wayfinder tickets first, then focus on Week 1.

Workflow:
1. Run /grill-me to confirm local paths, Python venv, and GPU driver assumptions.
2. Execute /plan and /implement to unpack docguru_engineer2_kit.zip, install dependencies, run --mock tests across all modules, start docker compose --profile gpu up -d, and test pst_extractor.py on sample .pst files.
3. If any host-level Docker/NVIDIA driver or credential step requires human action, generate an interactive bash script using /wizard.
4. End with /handoff so Week 2 can start cleanly.
```

### สัปดาห์ที่ 2: ระบบ Storage, SHA-256 Hash, Versioning & Quota Refund
**สรุปภาษาไทย**: ใช้ `/grill-with-docs` เพื่อล็อกสถาปัตยกรรมและบันทึก ADR/Glossary เรื่องการคิดเวอร์ชันและคืนพื้นที่ จากนั้นแปลง `storage_versioning_quota.py` เป็น PostgreSQL Schema + FastAPI APIs แบบ Test-First (`/tdd`) เพื่อยืนยันว่าลบไฟล์แล้วคืนพื้นที่ GB ทันทีและข้ามการ Embed ไฟล์ที่ SHA-256 ซ้ำ

```text
/goal /plan /grill-with-docs /domain-modeling
Lead Orchestrator: hydrogen (medium effort). Delegate schema, FastAPI implementation, and tests to Worker Subagent: 6 luna (high effort).

Goal: Productionize storage_versioning_quota.py into PostgreSQL schemas and FastAPI endpoints for uploading and deleting files (.txt, .docx, .csv, .xlsx, .pdf, .pst) with SHA-256 deduplication, file versioning, and immediate GB quota refund on delete.

Workflow:
1. Start with /grill-with-docs and /domain-modeling to lock entity definitions (Document, DocumentVersion, TenantQuota, StorageTransaction) and record an ADR on atomic quota refund and hash-skip rules.
2. Run /to-spec and /to-tickets to break the work into vertical tracer-bullet tickets.
3. Execute /tdd and /implement-spec (applying /codebase-design for deep, clean storage modules): write failing integration tests first proving that identical SHA-256 skips re-embedding and deleting a file immediately refunds exact GB quota under concurrent requests.
4. Finish with /code-review (Standards + Spec) and /pr.
```

### สัปดาห์ที่ 3: ตั้งค่า Qdrant `docsearch_prod` & RBAC Hard-Filter
**สรุปภาษาไทย**: ซักถามสเปก Quantization (`TQ4` vs `Turbo4`) และ Memory Tiers (`cold` / `pinned`) ให้ขาดด้วย `/grill-with-docs` แล้วให้ Agent รัน `init_collection()` สร้าง Named Vectors (`dense` + `bm25` Per-Tenant IDF Language-Neutral), 10 Payload Indexes ครบชุด และผูก `is_unchanged()` / `deprecate_old_versions()` เข้าท่ออัปโหลด

```text
/goal /plan /grill-with-docs
Lead Orchestrator: hydrogen (medium effort). Delegate Qdrant client code and integration tests to Worker Subagent: 6 luna (high effort).

Goal: Initialize and wire the Qdrant v1.19+ docsearch_prod collection with Named Vectors (dense + language-neutral bm25 with Per-Tenant IDF), TurboQuant 4-bit (TQ4) or Turbo4 quantization, Memory Tiers (cold original vectors on disk, pinned quantized vectors in RAM), all 10 Payload Indexes (including tenant_id, allowed_roles, is_latest, version, file_path with prefix=True, page_number, pageindex_doc_id), and upload-pipeline hooks for is_unchanged() and deprecate_old_versions().

Constraints:
- Strictly use client.query_points() (/query API). Never use deprecated /search, /recommend, or /discover endpoints.
- Enforce database-level RBAC hard-filter via allowed_roles and tenant_id.

Workflow:
1. Run /grill-with-docs to finalize TQ4 vs Turbo4 rescoring trade-offs and document the decision in an ADR.
2. Run /to-spec and /to-tickets.
3. Implement with /tdd, /codebase-design, and /implement-spec, verifying with automated tests that re-uploading an unchanged file skips upsert and uploading a new version flips old chunks to is_latest=False.
4. Run /code-review and /pr.
```

### สัปดาห์ที่ 4: เชื่อมท่อ `/v1/query` + Metering + Chat Log Export
**สรุปภาษาไทย**: เชื่อม Endpoint `/v1/query` เข้ากับ Hybrid RRF, บังคับ RBAC + `is_latest=True`, ใส่ Header `X-Qdrant-Route-Affinity`, ต่อ DuckDB และ `rerank_client.py` (ตัดตอบ "ไม่พบในเอกสาร" เมื่อคะแนนต่ำกว่าเกณฑ์) พร้อมระบบนับโควตาแบบ Query-based และ API Export ประวัติแชตเป็น CSV

```text
/goal /plan /grill-me
Lead Orchestrator: hydrogen (medium effort). Delegate FastAPI query pipeline, metering, and export tests to Worker Subagent: 6 luna (high effort).

Goal: Build the end-to-end /v1/query pipeline connected to build_hybrid_search_rrf_payload() with mandatory RBAC and is_latest=True hard-filters, X-Qdrant-Route-Affinity header (user_id/session_id), DuckDB tabular routing, rerank_client.py abstention gate, Query-based metering (1 query regardless of length for Cloud SaaS; unlimited for On-Premise), and a CSV Export API for chat logs (Date, Dislike, Question, Answer).

Workflow:
1. Use /grill-me to resolve edge cases: quota enforcement timing (pre-check vs post-debit on error), refusal response format, and CSV streaming pagination.
2. Synthesize with /to-spec and slice with /to-tickets.
3. Build using /tdd and /implement-spec, verifying RBAC isolation, route affinity header propagation, query metering counts, and CSV export integrity.
4. Run /code-review and /pr.
```

### สัปดาห์ที่ 5: LINE Webhook (OCR + ตรวจใบเสร็จซ้ำ) & API Key CRUD
**สรุปภาษาไทย**: ใช้ `/prototype` ทดลองต่อ LINE Content API กับ flow ตรวจจับใบเสร็จเบิกซ้ำก่อน เพื่อกันพลาดเรื่อง webhook timeout แล้วค่อยสร้างระบบจริงพร้อม Backend จัดการ API Key (สร้าง/คัดลอกครั้งเดียว/ลบ)

```text
/goal /plan /grill-me /prototype
Lead Orchestrator: hydrogen (medium effort). Delegate webhook workers, dedup integration, and API Key CRUD to Worker Subagent: 6 luna (high effort).

Goal: Extend line_webhook_mcp_stub.py to download images and documents from LINE Content API, enqueue them into the OCR and duplicate-receipt detection pipeline, and build secure API Key CRUD endpoints (create with one-time plaintext reveal + hashed storage, list masked keys, revoke/delete).

Workflow:
1. Run /grill-me to confirm LINE signature verification, async background processing (to avoid LINE webhook timeouts), and API key hashing/scoping rules.
2. Use /prototype to quickly validate the LINE Content API fetch-to-OCR and duplicate-receipt check flow.
3. Lock the design with /to-spec and /to-tickets, then implement with /tdd and /implement-spec.
4. Finish with /code-review and /pr.
```

### สัปดาห์ที่ 6: MCP Server, Redis Rate Limiter, Load Test & Client SDKs
**สรุปภาษาไทย**: เปิด MCP Tool `search_knowledge_base`, ย้าย `ApiKeyRateLimiter` จากหน่วยความจำขึ้น Redis, เขียนสคริปต์ Load Test ระดับ `c=10` ถึง `c=50` และสร้างตัวอย่าง Client สำหรับ Voicebot, Event Stream และ PitchSmith (ถ้าเจอ latency เกิน 200ms ให้จับเข้า `/diagnosing-bugs` ทันที)

```text
/goal /plan /grill-me /codebase-design
Lead Orchestrator: hydrogen (medium effort). Delegate MCP server, Redis limiter, load tests, and client examples to Worker Subagent: 6 luna (high effort).

Goal: Expose the search_knowledge_base MCP tool, migrate ApiKeyRateLimiter to Redis (sliding window or token bucket), build load test scripts covering concurrency c=10 to c=50, and create minimal reference clients for Voicebot, Event Stream, and PitchSmith.

Workflow:
1. Run /grill-me and /codebase-design to define MCP tool schemas, Redis failure fallback behavior, and rate-limit headers.
2. Run /to-spec and /to-tickets.
3. Build with /tdd and /implement-spec, then execute the c=10 to c=50 load tests.
4. If p95 retrieval latency exceeds 200ms or error rate spikes, immediately invoke /diagnosing-bugs to isolate bottlenecks before finalizing.
5. Finish with /code-review and /pr.
```

### สัปดาห์ที่ 7: รัน Live Eval ข้อ 4 (RBAC) & ข้อ 5 (Speed/Storage/Cost) + PageIndex
**สรุปภาษาไทย**: สั่งรัน `run_phase1_eval.py --mode live` ทั้ง `c=1` และ `c=10` เทียบกับ `HybridQdrantPageIndexRunner` สำหรับเอกสารยาว (>50 หน้า) ส่งออก `phase1_benchmark_summary.csv` และให้ `/research` สรุปผลเป็นรายงาน Markdown เพื่อยืนยัน KPI (RBAC บล็อก 100%, p95 ≤ 200ms, RAM ลด ≥ 75%)

```text
/goal /plan /grill-me /research
Lead Orchestrator: hydrogen (medium effort). Delegate live benchmark execution and trace analysis to Worker Subagent: 6 luna (high effort).

Goal: Execute run_phase1_eval.py --mode live at concurrency c=1 and c=10 for Eval #4 (RBAC 100% block rate, 0% leakage) and Eval #5 (p95 retrieval <= 200ms, RAM reduction >= 75%, THB cost per 1,000 queries), run HybridQdrantPageIndexRunner on >50-page documents (viable only if Recall wins by >= +5pp at p95 <= 5s on Local LLM), and export phase1_benchmark_summary.csv.

Workflow:
1. Run /grill-me to verify live Qdrant, vLLM/DGX Spark endpoints, and test tenant credentials.
2. Run /implement to execute the live eval suite and produce phase1_benchmark_summary.csv plus per-query .jsonl traces.
3. If any KPI fails (especially any RBAC leakage or latency regression), invoke /diagnosing-bugs immediately to pinpoint root causes.
4. Use /research to capture verified benchmark findings in a Markdown report and close with /retro.
```

### สัปดาห์ที่ 8: แพ็กเกจ Air-gapped (DGX Spark) & Maintenance Worker ระยะยาว
**สรุปภาษาไทย**: เขียนสคริปต์ `docker save` + รวม Offline Model Bundle สำหรับติดตั้งแบบไม่ต่อเน็ตบนเครื่อง DGX Spark, ตั้ง Cron/Worker ดูแลดรรชนีและ Re-ranking เมื่อข้อมูลสะสมเกิน 6 เดือน และสร้าง `/wizard` สำหรับทีมหน้างานติดตั้งจริง

```text
/goal /plan /grill-with-docs /wizard
Lead Orchestrator: hydrogen (medium effort). Delegate packaging scripts, maintenance cron workers, and verification to Worker Subagent: 6 luna (high effort).

Goal: Build the Air-gapped On-Premise deployment bundle for NVIDIA DGX Spark (docker save image exporter, offline model weights packager, checksum manifest) and implement scheduled Maintenance Cron/Worker jobs for long-term index optimization, orphan cleanup, and periodic re-ranking audits (>6 months data growth).

Workflow:
1. Run /grill-with-docs to finalize air-gapped folder layout, model weight checksums, backup/restore policy, and maintenance cadence, recording an operational ADR.
2. Run /to-spec and /to-tickets.
3. Execute /implement and /tdd to verify offline load/boot scripts and dry-run maintenance jobs.
4. Generate an interactive deployment bash script with /wizard for human operators installing on customer DGX Spark hardware.
5. Finish with /code-review, /pr, /retro, and /handoff.
```

## 4. Prompt สำเร็จรูปสำหรับใช้เสริมระหว่างสัปดาห์ (Utility Prompts)

### ปิดจ๊อบประจำสัปดาห์และส่งไม้ต่อ (End-of-Week Gate)
```text
/code-review /pr /retro /handoff
Review all changes from this week against both repo coding standards and the originating spec. Draft the PR body, run a short retrospective capturing lessons learned and performance numbers, and generate a clean handoff document for next week's session.
```

### เมื่อไม่แน่ใจว่าจังหวะนี้ควรใช้สกิลไหน (Skill Router)
```text
/ask-matt
I am currently on Week [X] of DocSearch Engineer 2 and hit [describe issue or decision]. Which Matt Pocock skill and sequence should we run next?
```

### เมื่อคำตอบของ Agent ซับซ้อนหรือหลุดประเด็น
```text
/wait-what
Stop and re-pitch the last message concisely in plain language, focusing only on the concrete decision or blocker right now.
```
