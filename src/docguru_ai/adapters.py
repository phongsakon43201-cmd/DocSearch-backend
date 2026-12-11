"""Adapter ของ E1 ที่ตรงกับ Protocol ของ Engineer 2 (src/docguru_backend/*.py ใน repo E2) — E2 ไม่ต้องแก้โค้ด แค่ส่งตัวนี้เข้าไป:

  QueryService(pool, store, reranker=E1RerankerAdapter(), duckdb_router=E1TabularQueryAdapter())
  LineWebhookService(pool, fetcher, receipt_inspector=E1ReceiptInspectorAdapter())

สเกลคะแนน: `score` / `confidence_score` / `threshold` เป็นค่า 0.00–1.00 (bge-reranker-v2-m3 ผ่าน sigmoid)
ตรงกับ QueryRequest.threshold (ge=0, le=1) ของ E2 และช่องตั้งค่า threshold ใน Frontend ของ E3
"""
from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Callable

from .config import settings
from docguru_backend.duckdb_router import TabularQueryResult
from docguru_backend.embeddings import embedder_mode


# ---------------------------------------------------------------- RerankerAdapter (rerank_client.py)
class E1RerankerAdapter:
    """bge-reranker-v2-m3 + Abstention Gate
    rank(): ให้คะแนนใหม่จาก chunk_text แล้วเรียงมากไปน้อย
      - "score"            คะแนน reranker 0..1 (QueryService.abstains ของ E2 อ่านช่องนี้)
      - "confidence_score" ค่าเดียวกัน ชื่อที่ Frontend ใช้แสดง
      - "retrieval_score"  คะแนน RRF เดิมจาก Qdrant (ไม่ใช่ความมั่นใจ ค่าประมาณ 0.01–0.03)"""

    def __init__(self, threshold: float | None = None, scorer: Callable[[list[list[str]]], list[float]] | None = None):
        threshold = settings.rerank_threshold if threshold is None else threshold
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("threshold ต้องอยู่ในช่วง 0.00–1.00 (ไม่ใช่เปอร์เซ็นต์)")
        self.threshold = float(threshold)
        self._scorer = scorer

    def _score(self, pairs: list[list[str]]) -> list[float]:
        if self._scorer is not None:
            return list(self._scorer(pairs))
        from .index import reranker
        s = reranker().compute_score(pairs, normalize=True, max_length=512, batch_size=10)
        return s if isinstance(s, list) else [s]

    def rank(self, question: str, candidates: list[dict]) -> list[dict]:
        if not candidates:
            return []
        if self._scorer is None and embedder_mode() == "deterministic":
            # Use the deterministic retrieval score as the local ranking signal;
            # the configured reranker remains exclusive to vLLM mode.
            scores = [c.get("retrieval_score", c.get("score", 0.0)) for c in candidates]
        else:
            scores = self._score([[question, c.get("chunk_text", "")] for c in candidates])
        out = []
        for c, s in zip(candidates, scores):
            s = round(min(1.0, max(0.0, float(s))), 4)
            out.append({**c, "retrieval_score": c.get("retrieval_score", c.get("score")), "score": s,
                        "confidence_score": s})
        return sorted(out, key=lambda c: c["score"], reverse=True)

    def abstains(self, candidates: list[dict]) -> tuple[bool, float]:
        top = float(candidates[0].get("score", 0.0)) if candidates else 0.0
        return top < self.threshold, top


# ---------------------------------------------------------------- BM25 query hook (แก้จุดที่ 1 ของ E2)
def sparse_query_vectors(text: str) -> tuple[list[int], list[float]]:
    """ลายเซ็นเดียวกับ QdrantStore.sparse_query_vectors ของ E2 แต่ตัดคำไทยก่อน (PyThaiNLP) แล้วใช้สูตร token id ของ E2
    E2 ใช้ได้โดย: store.sparse_query_vectors = docguru_ai.adapters.sparse_query_vectors"""
    from .contract import bm25_vector
    return bm25_vector(text)


# ---------------------------------------------------------------- TabularQueryAdapter (duckdb_router.py)
class E1TabularQueryAdapter:
    """Excel/CSV ที่ E1 นำเข้า (openpyxl แก้ merged cells -> DuckDB) + Text-to-SQL (DESCRIBE + 3 แถว + retry 1 รอบ)
    ใช้เฉพาะตารางของ doc_id ที่อยู่ใน sources ซึ่ง E2 กรองสิทธิ์มาแล้ว (ไม่ข้ามสิทธิ์)
    answer() คืน str ตาม Protocol; ผลแบบมีโครงสร้าง (ตาราง/กราฟสำหรับ A2UI) เก็บไว้ที่ self.last_result"""

    TABULAR_EXT = (".csv", ".xlsx", ".xls")

    def __init__(self) -> None:
        self.last_result: dict | None = None
        self.last_route: str | None = None

    @staticmethod
    def _tables(sources: list[dict]) -> list[str]:
        from . import tables
        seen, names = set(), []
        for s in sources:
            d = s.get("doc_id")
            if d and d not in seen:
                seen.add(d)
                names += [t["table"] for t in tables.tables_for(d, ["*"])]
        return names

    def is_tabular(self, question: str, sources: list[dict]) -> bool:
        if any(str(s.get("file_path", "")).lower().endswith(self.TABULAR_EXT) for s in sources[:3]):
            return True
        return bool(self._tables(sources[:3]))

    def query(self, question: str, table_names: list[str]) -> dict:
        from . import llm, tables
        from .answer import SQL_RETRY, SQL_SYSTEM, _clean_sql

        prompt = "\n\n".join(tables.describe(n) for n in table_names) + f"\n\nคำถาม: {question}"
        sql, attempts = "", 1
        try:
            obj, _ = llm.chat_json(SQL_SYSTEM, prompt, max_tokens=1024)
            sql = _clean_sql(obj.get("sql", ""))
            cols, rows = tables.run_readonly(sql, table_names)
        except Exception as e:  # self-correction 1 รอบ
            attempts = 2
            obj, _ = llm.chat_json(SQL_SYSTEM, prompt + "\n\n" + SQL_RETRY.format(sql=sql or "(ไม่มี)", error=str(e)[:400]),
                                   max_tokens=1024)
            sql = _clean_sql(obj.get("sql", ""))
            cols, rows = tables.run_readonly(sql, table_names)
        return {"sql": sql, "columns": cols, "rows": rows, "attempts": attempts, "chart": bool(obj.get("chart"))}

    @staticmethod
    def _deterministic_csv_fallback(table_name: str) -> TabularQueryResult:
        """Return a small, literal CSV sample when local deterministic mode has no LLM."""
        from . import tables
        from .answer import to_blocks

        table_columns, table_rows = tables.run_readonly(
            f'SELECT * FROM "{table_name}"', [table_name], limit=5,
        )
        columns = [str(column) for column in table_columns[:20]]
        rows = [
            [value if value is None or isinstance(value, (str, int, float, bool)) else str(value)
             for value in row[:20]]
            for row in table_rows
        ]

        answer = (
            f"LLM ไม่พร้อมใช้งาน จึงแสดงข้อมูล {len(rows)} แถวแรกจาก CSV ที่ค้นพบโดยตรง\n"
            + "\n".join(
                ", ".join(f"{column}: {value}" for column, value in zip(columns, row))
                for row in rows
            )
            if rows else "ไม่พบแถวข้อมูลใน CSV ที่ค้นพบ"
        )
        blocks = to_blocks(answer, table={"columns": columns, "rows": rows} if columns else None)
        return TabularQueryResult(answer, a2ui_blocks=blocks)

    def answer(self, question: str, sources: list[dict]) -> TabularQueryResult:
        names = self._tables(sources)
        if not names:
            self.last_result = None
            return TabularQueryResult("")
        from . import llm, tables
        csv_names = []
        seen_csv_names = set()
        for source in sources:
            doc_id = source.get("doc_id")
            if not doc_id or not str(source.get("file_path", "")).lower().endswith(".csv"):
                continue
            for table in tables.tables_for(doc_id, ["*"]):
                name = table["table"]
                if name not in seen_csv_names:
                    seen_csv_names.add(name)
                    csv_names.append(name)
        if embedder_mode() == "deterministic" and csv_names and not llm.available():
            result = self._deterministic_csv_fallback(csv_names[0])
            table_block = next((block for block in result.a2ui_blocks or [] if block["type"] == "table"), {})
            self.last_result = {
                "columns": table_block.get("columns", []), "rows": table_block.get("rows", []),
                "sql": None, "chart": False, "fallback": True,
            }
            return result
        r = self.query(question, names)
        self.last_result = r
        return self.to_result(r["columns"], r["rows"], r["sql"], r["chart"])

    @staticmethod
    def to_result(cols: list, rows: list, sql: str | None = None, chart: bool = False) -> TabularQueryResult:
        """แปลงผล SQL เป็น TabularQueryResult: ข้อความสรุป + บล็อก table (และ echarts ถ้าเป็นการเทียบตัวเลข)"""
        from .answer import _bar_chart, to_blocks

        if not rows:
            return TabularQueryResult("ไม่พบข้อมูลที่ตรงเงื่อนไขในตาราง", a2ui_blocks=[])
        if len(rows) <= 3:
            text = "; ".join(", ".join(f"{c}: {v}" for c, v in zip(cols, row)) for row in rows)
        else:
            text = f"ผลจากตาราง {len(rows)} แถว"
        table = {"columns": [str(c) for c in cols], "rows": [list(r) for r in rows[:200]]}
        echarts = _bar_chart(cols, rows) if chart or len(rows) > 1 else None
        return TabularQueryResult(text, a2ui_blocks=to_blocks(text, table=table, echarts=echarts))


# ---------------------------------------------------------------- DocumentIngestionAdapter (แก้จุดที่ 4 ของ E2)
class E1DocumentIngestionAdapter:
    """แทน QdrantStore.index_document ของ E2 ที่ decode ไฟล์เป็น UTF-8 ทั้งก้อน: ส่งไฟล์จริงเข้า Document Router ของ E1
    (.pdf + OCR Router, .xlsx merged cells -> DuckDB, .docx/.pptx/.html, .csv, .md, รูปภาพ) แล้วแบ่งชิ้นตามหน้า
    เขียนลง docsearch_prod ด้วย payload 10 ฟิลด์ — ลายเซ็นเดียวกับ QdrantStore.index_document (keyword-only)
    คืน False ถ้าเอกสารเดิม (doc_id + content_hash) ถูกนำเข้าแล้ว เหมือน is_unchanged() ของ E2"""

    def __init__(self, embedder: Callable[[str], list[float]] | None = None):
        self.embedder = embedder

    def parse(self, filename: str, content: bytes) -> str:
        """Implement E2's DocumentIngestionAdapter parser seam for QdrantStore."""
        parsed = self._parse_content(filename, content, Path(filename).stem)
        self.last_route = parsed.route
        return parsed.markdown

    @staticmethod
    def _parse_content(filename: str, content: bytes, doc_id: str):
        from . import parsing

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / Path(filename).name
            path.write_bytes(content)
            return parsing.parse(path, doc_id)

    def is_unchanged(self, tenant_id: str, doc_id: str, content_hash: str) -> bool:
        from qdrant_client import models
        from . import index

        flt = models.Filter(must=[models.FieldCondition(key=k, match=models.MatchValue(value=v)) for k, v in
                                  (("tenant_id", tenant_id), ("doc_id", doc_id), ("content_hash", content_hash),
                                   ("is_latest", True))])
        return index.client().count(index.COLLECTION, count_filter=flt, exact=True).count > 0

    def index_document(self, *, tenant_id: str, doc_id: str, version: int, content_hash: str, content: bytes,
                       filename: str, allowed_roles=("public",)) -> bool:
        from . import index, parsing, tables
        from docguru_backend.embeddings import EmbedderUnavailable, embedder_mode

        if self.is_unchanged(tenant_id, doc_id, content_hash):
            return False
        if self.embedder is None and embedder_mode() == "vllm":
            raise EmbedderUnavailable("No document embedder is configured")
        ext = Path(filename).suffix.lower()
        if ext not in parsing.SUPPORTED:
            raise ValueError(f"ไม่รองรับไฟล์ {ext} ({filename})")
        groups = ["all" if r == "public" else r for r in allowed_roles] or ["all"]
        parsed = self._parse_content(filename, content, doc_id)
        if parsed.tables:
            tables.register(parsed.tables, doc_id, filename, groups)
        self.last_route = parsed.route
        n = index.index_doc(doc_id, Path(filename).name, version, groups, parsed.markdown, content_hash=content_hash,
                            tenant_id=tenant_id, dense_embedder=self.embedder)
        return n > 0


# ---------------------------------------------------------------- ReceiptInspectorAdapter (line_webhook_service.py)
def _suffix(media_type: str, content: bytes) -> str:
    if content[:4] == b"%PDF":
        return ".pdf"
    if content[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if content[:3] == b"\xff\xd8\xff":
        return ".jpg"
    return ".pdf" if media_type == "file" else ".jpg"


class E1ReceiptInspectorAdapter:
    """ตรวจใบเสร็จซ้ำ 3 ชั้นของ E1 (SHA-256 / pHash เป็นสัญญาณ / tax_id+เลขที่+วันที่+ยอด) แยกตาม tenant
    OCR ใบเสร็จเดินผ่าน OCR Router (typhoon_ocr บน GPU, EasyOCR บน CPU) ทำงานใน thread แยกไม่บล็อก event loop"""

    async def inspect(self, *, tenant_id: str, message_id: str, media_type: str, content: bytes,
                      content_hash: str, submitted_by: str | None = None) -> dict:
        from . import receipts

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / f"{message_id}{_suffix(media_type, content)}"
            path.write_bytes(content)
            submitter = submitted_by or f"line:{message_id}"
            r = await asyncio.to_thread(receipts.check, path, submitter, submitter, True, tenant_id)
        return {**r, "tenant_id": tenant_id, "message_id": message_id, "media_type": media_type,
                "content_hash": content_hash, "inspector": "e1_receipt_dedup_v3"}




