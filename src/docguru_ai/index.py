"""ส่วนที่ 3–4: แบ่งชิ้น, Embedding BGE-M3, Qdrant ตามสัญญา `docsearch_prod` ของ E2, ค้นแบบ hybrid + สิทธิ์, rerank

สัญญา (contract.py): named vectors `dense` (BGE-M3 1024) + `bm25` (IDF, ตัดคำไทยก่อน), payload 10 ฟิลด์
ค้น 2 ทางแล้วรวมผลด้วย RRF ด้วยตัวกรองเดียวกับ QdrantStore._rbac_filter ของ E2
(tenant_id + is_latest + allowed_roles โดยเติม "public" ให้เสมอ) แล้ว rerank ด้วย E1RerankerAdapter
"""
from __future__ import annotations

import re
import threading
import uuid
from dataclasses import dataclass

from qdrant_client import QdrantClient, models

from docguru_backend.embeddings import (
    EmbedderUnavailable,
    deterministic_dense_embedding,
    embedder_mode,
)
from . import contract as C
from .config import settings

COLLECTION = C.COLLECTION_NAME
POINT_NAMESPACE = uuid.UUID("b118b663-c564-4d1e-ae07-486723e0e756")  # เดียวกับ QdrantStore ของ E2 (id ตรงกันข้ามระบบ)
PAGE_MARK = re.compile(r"^<!-- page:(\d+) -->$", re.M)

_lock = threading.RLock()
_client: QdrantClient | None = None
_embedder = None
_reranker = None


@__import__("atexit").register
def _close() -> None:  # ปิด Qdrant ให้เรียบร้อยตอนจบโปรแกรม (กัน error ตอน shutdown)
    if _client is not None:
        _client.close()


def _create_collection(c: QdrantClient) -> None:
    """สร้าง collection ตาม docsearch_prod_contract.json (เหมือน QdrantStore.initialize ของ E2)"""
    spec = C.contract()
    col = spec["collection"]
    dense = col["vectors"][C.DENSE]
    c.create_collection(
        COLLECTION,
        vectors_config={C.DENSE: models.VectorParams(
            size=dense["size"], distance=models.Distance.COSINE, on_disk=dense["on_disk"],
            quantization_config=models.TurboQuantization(turbo=models.TurboQuantQuantizationConfig(
                bits=models.TurboQuantBitSize.BITS4, always_ram=dense["quantization"]["always_ram"])))},
        sparse_vectors_config={C.BM25: models.SparseVectorParams(modifier=models.Modifier.IDF)},
        hnsw_config=models.HnswConfigDiff(**col["hnsw_config"]),
    )
    for idx in spec["payload_indexes"]:
        s = idx["field_schema"]
        s = {"type": s} if isinstance(s, str) else s
        t = s["type"]
        schema = (models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=s.get("is_tenant", False),
                                            prefix=s.get("prefix", False)) if t == "keyword"
                  else models.IntegerIndexParams(type=models.IntegerIndexType.INTEGER) if t == "integer"
                  else models.BoolIndexParams(type=models.BoolIndexType.BOOL) if t == "bool"
                  else models.TextIndexParams(type=models.TextIndexType.TEXT,
                                              tokenizer=models.TokenizerType[s["tokenizer"].upper()],
                                              lowercase=s["lowercase"]))
        c.create_payload_index(COLLECTION, field_name=idx["field_name"], field_schema=schema)


def client() -> QdrantClient:
    global _client
    with _lock:
        if _client is None:
            _client = (QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None, timeout=60)
                       if settings.qdrant_url else QdrantClient(path=str(settings.qdrant_path)))
            if not _client.collection_exists(COLLECTION):
                _create_collection(_client)
        return _client


def embedder():
    global _embedder
    with _lock:
        if _embedder is None:
            from FlagEmbedding import BGEM3FlagModel
            _embedder = BGEM3FlagModel(settings.embed_model, use_fp16=settings.device != "cpu", devices=settings.device)
        return _embedder


def reranker():
    global _reranker
    with _lock:
        if _reranker is None:
            from FlagEmbedding import FlagReranker
            _reranker = FlagReranker(settings.rerank_model, use_fp16=settings.device != "cpu", devices=settings.device)
        return _reranker


def encode_dense(texts: list[str], max_length: int = 1024):
    if embedder_mode() == "deterministic":
        import numpy as np

        return np.asarray([deterministic_dense_embedding(text) for text in texts], dtype=float)
    try:
        return embedder().encode(texts, return_dense=True, return_sparse=False, batch_size=8,
                                 max_length=max_length)["dense_vecs"]
    except EmbedderUnavailable:
        raise
    except Exception as error:
        raise EmbedderUnavailable("Configured local embedder is unavailable") from error


def bm25_sparse(text: str) -> models.SparseVector:
    idx, val = C.bm25_vector(text)
    return models.SparseVector(indices=idx, values=val)


# ---------------------------------------------------------------- chunking
def chunk(markdown: str, size: int | None = None, overlap: int | None = None,
          _stack: list | None = None) -> list[tuple[str, str]]:
    """แบ่งตามหัวข้อก่อน แล้วรวมย่อหน้าให้ยาวไม่เกิน size ตัวอักษร (ตารางไม่ถูกหั่นกลาง)
    คืน [(เส้นทางหัวข้อ, ข้อความ)] โดยใส่เส้นทางหัวข้อนำหน้าทุกชิ้น"""
    size = size or settings.chunk_chars
    overlap = overlap or settings.chunk_overlap
    out: list[tuple[str, str]] = []
    stack: list[tuple[int, str]] = _stack if _stack is not None else []
    for sec in re.split(r"(?m)(?=^#{1,6}\s)", markdown.strip()):
        sec = sec.strip()
        if not sec:
            continue
        m = re.match(r"(#{1,6})\s+(.*)", sec.splitlines()[0])
        if m:
            level = len(m.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, m.group(2).strip()))
        heading = " > ".join(t for _, t in stack)
        cur = ""
        for para in [p.strip() for p in re.split(r"\n\s*\n", sec) if p.strip()]:
            if cur and len(cur) + len(para) > size:
                out.append((heading, cur))
                cur = cur[-overlap:] if overlap and not cur.lstrip().startswith("|") else ""
            cur = f"{cur}\n\n{para}".strip() if cur else para
            while len(cur) > size * 2 and not cur.lstrip().startswith("|"):  # ย่อหน้ายาวมาก
                out.append((heading, cur[:size]))
                cur = cur[size - overlap:]
        if cur.strip():
            out.append((heading, cur))
    return [(h, f"[{h}]\n{t}" if h else t) for h, t in out]


def chunk_pages(markdown: str) -> list[tuple[int, str, str]]:
    """แบ่งชิ้นทีละหน้า (ตามเครื่องหมาย <!-- page:N --> ที่ parse_pdf ใส่ไว้) เส้นทางหัวข้อต่อเนื่องข้ามหน้า
    คืน [(page_number, heading, text)] — เอกสารที่ไม่มีหน้า (Word, Excel, อีเมล) นับเป็นหน้า 1"""
    parts = PAGE_MARK.split(markdown)
    pages = [(1, parts[0])] + [(int(parts[i]), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]
    stack: list = []
    return [(p, h, t) for p, md in pages if md.strip() for h, t in chunk(md, _stack=stack)]


# ---------------------------------------------------------------- write
def delete_doc(doc_id: str, tenant_id: str | None = None) -> None:
    with _lock:
        client().delete(COLLECTION, points_selector=models.FilterSelector(filter=models.Filter(must=[
            models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant_id or settings.tenant_id)),
            models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))])))


def build_payload(*, tenant_id: str, doc_id: str, content_hash: str, version: int, groups: list[str], source: str,
                  page_number: int, chunk_text: str) -> dict:
    """payload 10 ฟิลด์ตามสัญญา (ตรวจด้วย DocSearchChunkPayload ที่ห้ามมีฟิลด์เกิน)"""
    return C.DocSearchChunkPayload(
        tenant_id=tenant_id, doc_id=doc_id, content_hash=content_hash, version=version, is_latest=True,
        allowed_roles=C.roles_from_groups(groups), file_path=f"/{tenant_id}/{source}", page_number=page_number,
        chunk_text=chunk_text, pageindex_doc_id=doc_id).model_dump()


def index_doc(doc_id: str, source: str, version: int, groups: list[str], markdown: str, content_hash: str = "",
              tenant_id: str | None = None, dense_embedder=None) -> int:
    tenant_id = tenant_id or settings.tenant_id
    pieces = chunk_pages(markdown)
    if not pieces:
        return 0
    if dense_embedder is None:
        dense = encode_dense([t for _, _, t in pieces])
    else:
        try:
            dense = [dense_embedder(t) for _, _, t in pieces]
        except EmbedderUnavailable:
            raise
        except Exception as error:
            raise EmbedderUnavailable("Configured embedder is unavailable") from error
    points = [
        models.PointStruct(
            id=str(uuid.uuid5(POINT_NAMESPACE, f"{tenant_id}\0{doc_id}\0{version}\0{i}")),
            vector={C.DENSE: dense[i].tolist() if hasattr(dense[i], "tolist") else list(dense[i]),
                    C.BM25: bm25_sparse(t)},
            payload=build_payload(tenant_id=tenant_id, doc_id=doc_id, content_hash=content_hash, version=version,
                                  groups=groups, source=source, page_number=p, chunk_text=t))
        for i, (p, _, t) in enumerate(pieces)
    ]
    with _lock:
        client().upsert(COLLECTION, points=points)
        client().set_payload(
            COLLECTION,
            payload={"is_latest": False},
            points=models.Filter(
                must=[
                    models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant_id)),
                    models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id)),
                    models.FieldCondition(key="version", range=models.Range(lt=version)),
                ]
            ),
            wait=True,
        )
    return len(points)


# ---------------------------------------------------------------- search
@dataclass
class Hit:
    score: float
    doc_id: str
    source: str
    heading: str
    text: str
    page: int = 1


def rbac_filter(tenant_id: str, groups: list[str]) -> models.Filter:
    """เหมือน QdrantStore._rbac_filter ของ E2: tenant + is_latest + allowed_roles (เติม public เสมอ)"""
    roles = list(dict.fromkeys(["public", *C.roles_from_groups(groups)]))
    return models.Filter(must=[
        models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant_id)),
        models.FieldCondition(key="is_latest", match=models.MatchValue(value=True)),
        models.FieldCondition(key="allowed_roles", match=models.MatchAny(any=roles))])


def search(question: str, groups: list[str], top_k: int = 5, candidates: int = 10,
           threshold: float | None = None, tenant_id: str | None = None) -> tuple[list[Hit], dict]:
    """กรองสิทธิ์ -> dense + bm25 (RRF) -> rerank (0..1) -> ตัดคะแนนต่ำกว่าเกณฑ์"""
    import time

    from .adapters import E1RerankerAdapter

    threshold = settings.rerank_threshold if threshold is None else threshold
    acl = rbac_filter(tenant_id or settings.tenant_id, groups)
    t0 = time.perf_counter()
    dense = encode_dense([question], max_length=128)[0].tolist()
    t1 = time.perf_counter()
    with _lock:
        res = client().query_points(
            COLLECTION,
            prefetch=[models.Prefetch(query=dense, using=C.DENSE, limit=candidates, filter=acl),
                      models.Prefetch(query=bm25_sparse(question), using=C.BM25, limit=candidates, filter=acl)],
            query=models.FusionQuery(fusion=models.Fusion.RRF), limit=candidates, with_payload=True,
        ).points
    t2 = time.perf_counter()
    info = {"embed_ms": (t1 - t0) * 1000, "search_ms": (t2 - t1) * 1000, "rerank_ms": 0.0, "top_score": 0.0,
            "candidates": len(res)}
    if not res:
        return [], info
    ranked = E1RerankerAdapter(threshold=threshold).rank(question, [{"score": float(p.score or 0), **p.payload}
                                                                    for p in res])
    info["rerank_ms"] = (time.perf_counter() - t2) * 1000
    info["top_score"] = ranked[0]["score"]
    hits = []
    for c in ranked:
        if c["score"] < threshold:
            continue
        m = re.match(r"\[(.*?)\]\n", c["chunk_text"])
        hits.append(Hit(c["score"], c["doc_id"], c["file_path"].rsplit("/", 1)[-1], m.group(1) if m else "",
                        c["chunk_text"], c["page_number"]))
    return hits[:top_k], info
