"""Contract integration กับ Engineer 2: payload 10 ฟิลด์, named vectors dense/bm25, BM25 token id และ Protocol ทั้ง 3 ตัว
เทียบกับโค้ดของ E2 ตรง ๆ (import จาก repo ของ E2 ที่ DOCGURU_E2_REPO; ถ้าไม่มีในเครื่อง ข้ามเฉพาะข้อที่ต้องใช้)"""
import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from docguru_ai import contract as C

E2 = Path(os.environ.get("DOCGURU_E2_REPO", Path(__file__).resolve().parents[2]))
needs_e2 = pytest.mark.skipif(not (E2 / "src" / "docguru_backend").exists(), reason="ไม่มี repo ของ E2 ในเครื่อง")


@pytest.fixture(scope="module")
def e2():
    sys.path.insert(0, str(E2 / "src"))
    from docguru_backend import contracts, duckdb_router, line_webhook_service, rerank_client
    return SimpleNamespace(contracts=contracts, duckdb=duckdb_router, line=line_webhook_service, rerank=rerank_client)


def sample_payload(**over):
    p = dict(tenant_id="t1", doc_id="d1", content_hash="abc", version=1, is_latest=True, allowed_roles=["public"],
             file_path="/t1/policy.pdf", page_number=3, chunk_text="ลาพักร้อนได้ปีละ 12 วัน", pageindex_doc_id="d1")
    p.update(over)
    return p


# ---------------------------------------------------------------- payload 10 ฟิลด์
def test_payload_has_exactly_the_10_contract_fields():
    required = C.contract()["payload_schema"]["required"]
    assert len(required) == 10
    assert set(C.DocSearchChunkPayload.model_fields) == set(required)


def test_payload_rejects_extra_fields():
    with pytest.raises(Exception):
        C.DocSearchChunkPayload(**sample_payload(text="old field name"))


@needs_e2
def test_payload_validates_against_e2_model(e2):
    e1 = C.DocSearchChunkPayload(**sample_payload()).model_dump()
    assert e2.contracts.DocSearchChunkPayload.model_validate(e1).model_dump() == e1


def test_snapshot_matches_live_e2_contract():
    live = E2 / "docs" / "contracts" / "docsearch_prod_contract.json"
    if not live.exists():
        pytest.skip("ไม่มี repo ของ E2")
    assert json.loads(live.read_text(encoding="utf-8")) == C.contract(), "E2 เปลี่ยน contract แล้ว ต้องอัปเดต snapshot"


# ---------------------------------------------------------------- vectors
def test_vector_names_follow_contract():
    c = C.contract()["collection"]
    assert set(c["vectors"]) == {C.DENSE} and c["vectors"][C.DENSE]["size"] == C.DENSE_DIMENSIONS
    assert set(c["sparse_vectors"]) == {C.BM25} and c["sparse_vectors"][C.BM25]["modifier"] == "idf"


@needs_e2
def test_bm25_token_ids_identical_to_e2_for_spaced_text(e2):
    text = "Form FM-FIN-012-A hotel limit 180 USD hotel"
    assert C.bm25_from_tokens(text) == e2.contracts.build_sparse_bm25_vector(text)


@needs_e2
def test_thai_bm25_needs_pretokenizing_on_both_sides(e2):
    doc, question = "พนักงานลาพักร้อนได้ปีละ 12 วันทำการ", "ลาพักร้อนได้กี่วัน"
    # วิธีของ E2 ตรง ๆ: ทั้งประโยคไทยเป็น token เดียว -> คำถามกับเอกสารไม่มี token ร่วมกันเลย
    raw_d, raw_q = e2.contracts.build_sparse_bm25_vector(doc), e2.contracts.build_sparse_bm25_vector(question)
    assert not set(raw_d[0]) & set(raw_q[0])
    # ตัดคำก่อน (ทั้งสองฝั่ง) -> มีคำร่วม เช่น "ลาพักร้อน" และ id ยังคำนวณด้วยสูตรของ E2
    d, q = C.bm25_vector(doc), C.bm25_vector(question)
    assert set(d[0]) & set(q[0])
    assert d == e2.contracts.build_sparse_bm25_vector(C.pretokenize(doc))


def test_groups_map_to_roles():
    assert C.roles_from_groups(["all", "hr"]) == ["public", "hr"]


# ---------------------------------------------------------------- Protocol ทั้ง 3 ตัว
@needs_e2
def test_e1_adapters_satisfy_e2_protocols(e2):
    from docguru_ai.adapters import E1ReceiptInspectorAdapter, E1RerankerAdapter, E1TabularQueryAdapter

    assert isinstance(E1RerankerAdapter(scorer=lambda p: [0.5] * len(p)), e2.rerank.RerankerAdapter)
    assert isinstance(E1TabularQueryAdapter(), e2.duckdb.TabularQueryAdapter)
    assert isinstance(E1ReceiptInspectorAdapter(), e2.line.ReceiptInspectorAdapter)


def test_reranker_uses_normalized_0_to_1_scale_and_feeds_e2_abstention():
    from docguru_ai.adapters import E1RerankerAdapter

    cands = [{"score": 0.031, "chunk_text": "วันหยุดประจำปี 13 วัน"}, {"score": 0.016, "chunk_text": "แบบฟอร์ม FM-FIN-04-02"}]
    fake = lambda pairs: [0.03 if "วันหยุด" in p[1] else 0.91 for p in pairs]  # noqa: E731
    r = E1RerankerAdapter(threshold=0.30, scorer=fake)
    ranked = r.rank("แบบฟอร์มเบิกค่าเดินทางรหัสอะไร", cands)
    assert [c["score"] for c in ranked] == [0.91, 0.03]          # "score" = คะแนน reranker 0..1 (E2 abstains อ่านช่องนี้)
    assert ranked[0]["retrieval_score"] == 0.016                  # คะแนน RRF เดิมเก็บไว้แยก
    assert all(0.0 <= c["confidence_score"] <= 1.0 for c in ranked)
    assert r.abstains(ranked) == (False, 0.91)
    assert r.abstains(r.rank("วิธีทำต้มยำกุ้ง", [cands[0]])) == (True, 0.03)
    with pytest.raises(ValueError):
        E1RerankerAdapter(threshold=30)                           # กันการใส่เปอร์เซ็นต์ผิดสเกล


@pytest.mark.skipif(__import__("importlib").util.find_spec("easyocr") is None,
                    reason="requires optional EasyOCR dependency")
def test_receipt_inspector_is_async_and_tenant_scoped(tmp_path):
    from docguru_ai.adapters import E1ReceiptInspectorAdapter

    img = Path(__file__).resolve().parents[2] / "eval" / "e1" / "receipts" / "1_receipt_A.png"
    content = img.read_bytes()
    import hashlib
    h = hashlib.sha256(content).hexdigest()
    a = E1ReceiptInspectorAdapter()
    first = asyncio.run(a.inspect(tenant_id="t1", message_id="m1", media_type="image", content=content, content_hash=h))
    again = asyncio.run(a.inspect(tenant_id="t1", message_id="m2", media_type="image", content=content, content_hash=h))
    other = asyncio.run(a.inspect(tenant_id="t2", message_id="m3", media_type="image", content=content, content_hash=h))
    assert first["status"] == "ok" and again["status"] == "duplicate" and again["reason"] == "EXACT_FILE"
    assert other["status"] == "ok"  # คนละ tenant ต้องไม่เห็นใบเสร็จของกันและกัน
    assert first["tenant_id"] == "t1" and first["content_hash"] == h and first["message_id"] == "m1"



