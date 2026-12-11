"""สัญญากับ Engineer 2: collection `docsearch_prod` (contracts/e2/docsearch_prod_contract.json, snapshot จาก E2 commit ใน SOURCE.txt)

- named vectors: `dense` (BGE-M3 1024, Cosine, TurboQuant 4-bit) + `bm25` (sparse, modifier IDF)
- payload 10 ฟิลด์ (DocSearchChunkPayload): tenant_id, doc_id, content_hash, version, is_latest, allowed_roles,
  file_path, page_number, chunk_text, pageindex_doc_id
- BM25 token id: 32 bit แรกของ SHA-1 (big-endian) ของแต่ละ token, ค่า = จำนวนครั้ง (ตาม build_sparse_bm25_vector ของ E2)

ความต่างที่ E1 เพิ่ม (แจ้ง E2 แล้ว): ภาษาไทยไม่เว้นวรรค ถ้าใช้ text.lower().split() ตรง ๆ ทั้งประโยคจะเป็น token เดียว
จึงตัดคำด้วย PyThaiNLP แล้วต่อด้วยช่องว่างก่อน ส่วนการหา token id และการนับใช้สูตรเดียวกับ E2 ทุกประการ
ฝั่ง query ของ E2 ต้องเรียก pretokenize() แบบเดียวกัน ไม่งั้นคำถามภาษาไทยจะไม่ตรง BM25 เลย
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, ConfigDict

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_FILE = ROOT / "contracts" / "e2" / "docsearch_prod_contract.json"

COLLECTION_NAME = "docsearch_prod"
DENSE = "dense"
BM25 = "bm25"
DENSE_DIMENSIONS = 1024


class DocSearchChunkPayload(BaseModel):
    """ตรงกับ DocSearchChunkPayload ของ E2 ทุกฟิลด์ (ห้ามมีฟิลด์เกิน)"""
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    doc_id: str
    content_hash: str
    version: int
    is_latest: bool
    allowed_roles: list[str]
    file_path: str
    page_number: int
    chunk_text: str
    pageindex_doc_id: str


def contract() -> dict:
    return json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))


def pretokenize(text: str) -> str:
    """ตัดคำไทยด้วย PyThaiNLP (newmm) แล้วต่อด้วยช่องว่าง — ภาษาอังกฤษ/ตัวเลขคงเดิม"""
    from pythainlp.tokenize import word_tokenize

    return " ".join(t.strip() for t in word_tokenize(text, engine="newmm", keep_whitespace=False) if t.strip())


def bm25_from_tokens(text: str) -> tuple[list[int], list[float]]:
    """สูตรเดียวกับ build_sparse_bm25_vector ของ E2 (whitespace split, lowercase, SHA-1 32 bit big-endian, นับความถี่)"""
    counts = Counter(int.from_bytes(hashlib.sha1(tok.encode("utf-8")).digest()[:4], "big") for tok in text.lower().split())
    indices = sorted(counts)
    return indices, [float(counts[i]) for i in indices]


def bm25_vector(text: str) -> tuple[list[int], list[float]]:
    """ใช้ทั้งตอนเก็บและตอนค้น: ตัดคำไทยก่อน แล้วใช้สูตรของ E2"""
    return bm25_from_tokens(pretokenize(text))


def roles_from_groups(groups: list[str]) -> list[str]:
    """กลุ่มของ E1 -> allowed_roles ของ E2: "all" (ทุกคนเห็น) = "public" (E2 เติม public ให้ทุกคำค้นเสมอ)"""
    return list(dict.fromkeys("public" if g == "all" else g for g in groups))

