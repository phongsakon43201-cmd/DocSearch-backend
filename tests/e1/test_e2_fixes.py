"""เตรียมรับแพตช์ 4 จุดของ E2 (E1_INTEGRATION_HANDOFF.md): ทดสอบฝั่ง E1 กับโค้ด E2 ปัจจุบัน (commit 8fbd776)
เมื่อ E2 push แพตช์ ให้รันไฟล์นี้ + test_e2_contract.py ซ้ำกับ commit ใหม่"""
import inspect
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from docguru_ai import contract as C
from docguru_backend.duckdb_router import TabularQueryResult
from docguru_ai.adapters import (E1DocumentIngestionAdapter, E1RerankerAdapter, E1TabularQueryAdapter,
                                 sparse_query_vectors)
from docguru_ai.config import settings

E2 = Path(os.environ.get("DOCGURU_E2_REPO", Path(__file__).resolve().parents[2]))
needs_e2 = pytest.mark.skipif(not (E2 / "src" / "docguru_backend").exists(), reason="ไม่มี repo ของ E2")


@pytest.fixture(scope="module")
def e2():
    sys.path.insert(0, str(E2 / "src"))
    from docguru_backend import contracts, qdrant_store
    return contracts, qdrant_store


# ---------------------------------------------------------------- 1. pretokenize ใน BM25 query hook
@needs_e2
def test_query_hook_has_e2_signature_and_matches_thai_documents(e2):
    contracts, qdrant_store = e2
    assert list(inspect.signature(sparse_query_vectors).parameters) == \
        list(inspect.signature(qdrant_store.QdrantStore.sparse_query_vectors).parameters)[1:]
    doc_idx, _ = C.bm25_vector("พนักงานประจำมีสิทธิ์ลาพักร้อนปีละ 12 วันทำการ")
    q_idx, _ = sparse_query_vectors("ลาพักร้อนได้กี่วัน")
    assert set(q_idx) & set(doc_idx)                                   # หลังแก้: คำถามไทยตรงกับเอกสาร
    e2_q, _ = qdrant_store.QdrantStore.sparse_query_vectors(
        SimpleNamespace(pretokenize=None), "ลาพักร้อนได้กี่วัน"
    )
    assert not set(e2_q) & set(doc_idx)                                # ก่อนแก้ (โค้ด E2 ตอนนี้): ไม่ตรงเลย
    assert sparse_query_vectors("hotel limit 180") == contracts.build_sparse_bm25_vector("hotel limit 180")


# ---------------------------------------------------------------- 2. TabularQueryResult คืน blocks
def test_tabular_result_is_str_and_carries_blocks():
    r = E1TabularQueryAdapter.to_result(["แผนก", "วันลาที่ใช้ไป"], [["ขาย", 85], ["ไอที", 52]], 'SELECT ...', chart=True)
    assert isinstance(r, TabularQueryResult)
    types = [b["type"] for b in r.a2ui_blocks]
    assert types == ["markdown", "table", "echarts"]
    assert all(b.get("fallback_markdown") for b in r.a2ui_blocks[1:])
    assert all(b.get("fallback_markdown") for b in r.a2ui_blocks[1:])


def test_tabular_result_matches_a2ui_sample_block_shapes():
    import json
    sample = json.loads((Path(__file__).resolve().parents[2] / "docs" / "contracts" / "a2ui_sample_for_e3.json")
                        .read_text(encoding="utf-8"))
    ref = {b["type"]: set(b) for e in sample["examples"] for b in e["response"]["blocks"]}
    r = E1TabularQueryAdapter.to_result(["a", "b"], [["x", 1], ["y", 2]], chart=True)
    for b in r.a2ui_blocks:
        assert set(b) == ref[b["type"]], b["type"]


# ---------------------------------------------------------------- 3. DocumentIngestionAdapter
@needs_e2
def test_ingestion_adapter_has_e2_index_document_signature(e2):
    _, qdrant_store = e2
    e2_params = {k: p.kind for k, p in inspect.signature(qdrant_store.QdrantStore.index_document).parameters.items()
                 if k != "self"}
    e1_params = {k: p.kind for k, p in inspect.signature(E1DocumentIngestionAdapter.index_document).parameters.items()
                 if k != "self"}
    assert e1_params == e2_params


@pytest.mark.slow
@pytest.mark.skipif(not os.getenv("DOCGURU_E1_ENABLE_MODEL_TESTS"), reason="requires BGE-M3 model weights")
@pytest.mark.parametrize("fixture,needle", [("md_file", "ลาพักร้อนได้ปีละ 12"), ("html_file", "35,000"),
                                            ("bom_csv", "เชียงใหม่"), ("thai_financial_xlsx", "รายได้จากการขาย")])
def test_ingestion_adapter_parses_real_formats(fixture, needle, request, monkeypatch):
    from docguru_ai import index
    monkeypatch.setattr(index, "_client", None)
    path = request.getfixturevalue(fixture)
    a = E1DocumentIngestionAdapter()
    content = path.read_bytes()
    kw = dict(tenant_id="t1", doc_id=f"d-{fixture}", version=1, content_hash="h1", content=content,
              filename=path.name, allowed_roles=["public"])
    assert a.index_document(**kw) is True
    assert a.index_document(**kw) is False                            # เอกสารเดิม -> ไม่ embed ซ้ำ
    hits, _ = index.search(needle, ["all"], threshold=0.0, tenant_id="t1")
    assert any(needle in h.text for h in hits), a.last_route
    index._client.close()


# ---------------------------------------------------------------- 4. threshold 0.30 บนสเกล 0..1
def test_threshold_default_is_030_on_0_to_1_scale():
    assert settings.rerank_threshold == 0.30
    assert E1RerankerAdapter().threshold == 0.30





