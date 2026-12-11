# E1 → E2 / E3 Integration Handoff (Week 2–3)

อ้างอิง E2 commit `8fbd776` (migration 004) — snapshot อยู่ที่ `contracts/e2/` (E1 ไม่ได้แก้โค้ดของ E2)

## วิธีต่อ adapter ของ E1 เข้า E2 (ไม่ต้องแก้ Protocol ของ E2)

```python
from docguru_ai.adapters import E1RerankerAdapter, E1TabularQueryAdapter, E1ReceiptInspectorAdapter

QueryService(pool, qdrant_store,
             reranker=E1RerankerAdapter(threshold=0.30),        # RerankerAdapter.rank / abstains
             duckdb_router=E1TabularQueryAdapter())             # TabularQueryAdapter.is_tabular / answer
LineWebhookService(pool, HttpxLineContentFetcher(),
                   receipt_inspector=E1ReceiptInspectorAdapter())  # ReceiptInspectorAdapter.inspect (async)
```

| Protocol ของ E2 | ตัวของ E1 | ตรวจแล้ว |
|---|---|---|
| `rerank_client.RerankerAdapter` (threshold, rank, abstains) | `E1RerankerAdapter` — bge-reranker-v2-m3 | `isinstance` กับ Protocol จริงของ E2 ✅ |
| `duckdb_router.TabularQueryAdapter` (is_tabular, answer) | `E1TabularQueryAdapter` — openpyxl unmerge + DuckDB Text-to-SQL | ✅ |
| `line_webhook_service.ReceiptInspectorAdapter` (async inspect) | `E1ReceiptInspectorAdapter` — dedup 3 ชั้น แยก tenant | ✅ |

## สเกลคะแนน (ยืนยันแล้ว)
- `score` ที่ `E1RerankerAdapter.rank()` คืน = `confidence_score` = คะแนน reranker **0.00–1.00** (sigmoid) — `abstains()` ของ E2 อ่านช่องนี้ได้ทันที
- คะแนน RRF เดิมจาก Qdrant ย้ายไปไว้ที่ `retrieval_score` (ค่าราว 0.01–0.03 ไม่ใช่ความมั่นใจ)
- `threshold` รับเฉพาะ 0..1 (ใส่ 30 แทน 0.30 จะ error) ตรงกับ `QueryRequest.threshold (ge=0, le=1)` และ `project_settings.threshold`

## ⚠️ จุดที่ไม่ตรงกัน — ต้องตัดสินใจ

| # | ฝั่ง | เรื่อง | ผลกระทบ | ข้อเสนอ |
|---|---|---|---|---|
| 1 | E2 | `build_sparse_bm25_vector` ตัดคำด้วย `text.lower().split()` | ภาษาไทยไม่เว้นวรรค ทั้งประโยคเป็น token เดียว → **BM25 ภาษาไทยไม่ match เลย** (มีเทสต์พิสูจน์) | ฝั่ง query เรียก `pretokenize()` (PyThaiNLP newmm) ก่อน `build_sparse_bm25_vector` — E1 ใช้แบบนี้ตอนเก็บแล้ว token id ยังเป็นสูตรของ E2 |
| 2 | E2 | `api.create_app(rerank_threshold=0.01)` ตั้งไว้สำหรับคะแนน RRF | ถ้าต่อ `E1RerankerAdapter` แต่ยังส่ง 0.01 จะแทบไม่ปฏิเสธเลย | ใช้ 0.30 (ค่าที่ E1 วัดแล้วได้ refusal 100%) และให้ E3 แสดง/ตั้งค่าในสเกล 0.00–1.00 |
| 3 | E2 | `TabularQueryAdapter.answer()` คืน `str` | ส่งตาราง/กราฟ (A2UI) ให้ E3 ผ่าน Protocol นี้ไม่ได้ | E1 เก็บผลแบบมีโครงสร้างไว้ที่ `adapter.last_result` — เสนอเพิ่ม method `answer_blocks()` หรือให้ `/v1/query` คืน `blocks` |
| 4 | E2 | `QdrantStore.index_document()` decode bytes เป็น UTF-8 เป็นชิ้นเดียว, `page_number=1` | PDF/Excel/สแกนจะกลายเป็นขยะ | ให้ E2 เรียก ingest ของ E1 (Router → chunk ตามหน้า → payload 10 ฟิลด์) แทน; E1 ใส่ `page_number` จริงแล้ว |
| 5 | E2 | `ReceiptInspectorAdapter.inspect()` ไม่มีผู้ยื่น (user) | บอกไม่ได้ว่าใครยื่นซ้ำ | E1 ใช้ `line:<message_id>` ไปก่อน; เสนอเพิ่ม `submitted_by` |
| 6 | E2 | fixture `pst_extractor_mock` อ้าง `attachments/bonus_policy_2026.pdf` แต่ไม่มีไฟล์ | ทดสอบไฟล์แนบไม่ได้ | E1 รายงานเป็น `missing_attachments` (ไม่พัง) — ขอไฟล์แนบตัวอย่าง |
| 7 | E2 | `/v1/query` คืน `answer` = chunk_text ดิบ, ไม่มี LLM | E3 ไม่ได้คำตอบสรุป/บล็อก | E1 มี `answer.ask()` (A2UI) พร้อม — ต้องตกลงว่าใครเรียก LLM |
| 8 | E3 | ไม่พบสเปก A2UI ของ E3 ใน repo | — | E1 เสนอรูปแบบใน `a2ui_sample_for_e3.json` ให้ E3 ยืนยัน |
| 9 | ทีม | Master prompt บอก OpenThai Markdown pinned `v2.2.2` | ตอนตรวจ (11 ธ.ค.) Hub มีแค่ `main`, license บน Hub = "other" | ยืนยันกับ iapp ก่อน pin; อ่าน LICENSE ในไฟล์จริงก่อนนำไปขาย |

## payload 10 ฟิลด์ที่ E1 เขียน
`tenant_id, doc_id, content_hash (sha256 ทั้งเอกสาร), version, is_latest, allowed_roles ("all" → "public"), file_path (/<tenant>/<ไฟล์>), page_number (หน้าจริงของ PDF; ไฟล์ไม่มีหน้า = 1), chunk_text (นำหน้าด้วย [เส้นทางหัวข้อ]), pageindex_doc_id (= doc_id)`
named vectors: `dense` (BGE-M3 1024) + `bm25` (IDF) · point id = uuid5 namespace เดียวกับ `QdrantStore` ของ E2

