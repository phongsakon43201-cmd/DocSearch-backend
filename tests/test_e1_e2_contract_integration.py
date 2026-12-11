import asyncio
from types import SimpleNamespace

import pytest

from docguru_ai import contract
from docguru_ai.adapters import (
    E1DocumentIngestionAdapter,
    E1ReceiptInspectorAdapter,
    E1RerankerAdapter,
    E1TabularQueryAdapter,
)
from docguru_backend.duckdb_router import TabularQueryAdapter, TabularQueryResult
from docguru_backend.line_webhook_service import ReceiptInspectorAdapter
from docguru_backend.rerank_client import RerankerAdapter
from docguru_backend.qdrant_store import DocumentIndexingAdapter, DocumentIngestionAdapter, QdrantStore


def test_thai_bm25_pretokenizes_before_using_e2_token_hashes():
    document = "พนักงานลาพักร้อนได้ปีละ 12 วันทำการ"
    question = "ลาพักร้อนได้กี่วัน"

    assert contract.pretokenize(document) == "พนักงาน ลาพักร้อน ได้ ปี ละ 12 วันทำการ"
    doc_vector, query_vector = contract.bm25_vector(document), contract.bm25_vector(question)
    assert set(doc_vector[0]) & set(query_vector[0])


def test_e1_reranker_uses_e2_protocol_and_default_threshold():
    adapter = E1RerankerAdapter(scorer=lambda pairs: [0.45] * len(pairs))

    assert isinstance(adapter, RerankerAdapter)
    assert adapter.threshold == 0.30
    assert adapter.rank("คำถาม", [{"chunk_text": "คำตอบ"}])[0]["score"] == 0.45


def test_vllm_mode_keeps_model_reranker_fail_closed(monkeypatch):
    from docguru_ai import index

    monkeypatch.setenv("EMBEDDER_MODE", "vllm")
    monkeypatch.setattr(
        index, "reranker",
        lambda: (_ for _ in ()).throw(ModuleNotFoundError("No module named FlagEmbedding")),
    )

    with pytest.raises(ModuleNotFoundError, match="FlagEmbedding"):
        E1RerankerAdapter().rank("question", [{"chunk_text": "answer", "score": 0.9}])


def test_tabular_result_exposes_e2_a2ui_blocks():
    adapter = E1TabularQueryAdapter()
    result = adapter.to_result(["แผนก", "จำนวน"], [["ฝ่ายขาย", 12]])

    assert isinstance(adapter, TabularQueryAdapter)
    assert isinstance(result, TabularQueryResult)
    assert result.a2ui_blocks
    assert result.a2ui_blocks[0]["type"] == "markdown"


def test_document_ingestion_delegates_parsed_content_to_index(monkeypatch):
    from docguru_ai import index, parsing, tables

    parsed = SimpleNamespace(route="markdown", markdown="# Policy", tables=[])
    monkeypatch.setattr(parsing, "SUPPORTED", {".md"})
    monkeypatch.setattr(parsing, "parse", lambda path, doc_id: parsed)
    monkeypatch.setattr(tables, "register", lambda *args: None)
    monkeypatch.setattr(index, "index_doc", lambda *args, **kwargs: 2)
    adapter = E1DocumentIngestionAdapter()
    monkeypatch.setattr(adapter, "is_unchanged", lambda *args: False)

    assert isinstance(adapter, DocumentIngestionAdapter)

    indexed = adapter.index_document(
        tenant_id="tenant-a", doc_id="doc-a", version=3, content_hash="hash-a",
        content=b"# Policy", filename="policy.md", allowed_roles=("hr",),
    )

    assert indexed is True
    assert adapter.last_route == "markdown"


def test_qdrant_store_delegates_indexing_to_e1_adapter(monkeypatch):
    adapter = E1DocumentIngestionAdapter()
    calls = []
    monkeypatch.setattr(adapter, "index_document", lambda **kwargs: calls.append(kwargs) or True)
    store = QdrantStore("http://qdrant.test:6333", client=object(), ingestion_adapter=adapter)

    indexed = store.index_document(
        tenant_id="tenant-a", doc_id="doc-a", version=2, content_hash="hash-a",
        content=b"document", filename="document.pdf", allowed_roles=("hr",),
    )

    assert isinstance(adapter, DocumentIndexingAdapter)
    assert indexed is True
    assert calls == [{
        "tenant_id": "tenant-a", "doc_id": "doc-a", "version": 2,
        "content_hash": "hash-a", "content": b"document", "filename": "document.pdf",
        "allowed_roles": ("hr",),
    }]


def test_e1_index_writes_new_version_before_deprecating_previous(monkeypatch):
    from docguru_ai import index

    class FakeVector:
        def tolist(self):
            return [0.1, 0.2]

    class RecordingClient:
        def __init__(self):
            self.operations = []

        def upsert(self, collection, *, points):
            self.operations.append(("upsert", collection, points))

        def set_payload(self, collection, **kwargs):
            self.operations.append(("set_payload", collection, kwargs))

    client = RecordingClient()
    monkeypatch.setattr(index, "client", lambda: client)
    monkeypatch.setattr(index, "encode_dense", lambda texts: [FakeVector() for _ in texts])

    index.index_doc("doc-a", "policy.md", 2, ["hr"], "Policy text", "hash-a", "tenant-a")

    assert [operation[0] for operation in client.operations] == ["upsert", "set_payload"]
    assert client.operations[1][2]["payload"] == {"is_latest": False}


def test_receipt_inspector_adapter_returns_e2_receipt_shape(monkeypatch):
    from docguru_ai import receipts

    monkeypatch.setattr(
        receipts, "check",
        lambda *args: {"status": "ok", "reason": "NEW_RECEIPT"},
    )
    adapter = E1ReceiptInspectorAdapter()
    assert isinstance(adapter, ReceiptInspectorAdapter)
    result = asyncio.run(adapter.inspect(
        tenant_id="tenant-a", message_id="message-a", media_type="image",
        content=b"receipt bytes", content_hash="hash-a",
    ))

    assert result["status"] == "ok"
    assert result["tenant_id"] == "tenant-a"
    assert result["message_id"] == "message-a"
    assert result["content_hash"] == "hash-a"


