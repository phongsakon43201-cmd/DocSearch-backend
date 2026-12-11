from types import SimpleNamespace

import pytest

from docguru_backend.embeddings import EmbedderUnavailable
from docguru_ai import contract, index
from docguru_ai.adapters import E1DocumentIngestionAdapter


def test_e1_document_ingestion_uses_deterministic_dense_and_bm25_vectors(monkeypatch):
    monkeypatch.setenv("EMBEDDER_MODE", "deterministic")
    stored = {}

    class Client:
        def upsert(self, _collection, points):
            stored["points"] = points

        def set_payload(self, *_args, **_kwargs):
            pass

    monkeypatch.setattr(index, "client", lambda: Client())
    adapter = E1DocumentIngestionAdapter()
    monkeypatch.setattr(adapter, "is_unchanged", lambda *_args: False)
    monkeypatch.setattr(
        adapter, "_parse_content",
        lambda *_args: SimpleNamespace(markdown="# คู่มือ\n\nวันลาพักร้อน 12 วัน", route="text", tables=[]),
    )

    assert adapter.index_document(
        tenant_id="tenant", doc_id="handbook", version=1, content_hash="sha256",
        content=b"ignored by parser mock", filename="handbook.txt",
    ) is True
    point = stored["points"][0]
    dense = point.vector[contract.DENSE]
    sparse = point.vector[contract.BM25]
    assert len(dense) == 1024
    assert any(value != 0.0 for value in dense)
    expected_indices, expected_values = contract.bm25_vector(point.payload["chunk_text"])
    assert sparse.indices == expected_indices
    assert sparse.values == expected_values


def test_e1_vllm_default_maps_missing_local_model_to_unavailable(monkeypatch):
    monkeypatch.setenv("EMBEDDER_MODE", "vllm")
    monkeypatch.setattr(index, "embedder", lambda: (_ for _ in ()).throw(ModuleNotFoundError("FlagEmbedding")))

    with pytest.raises(EmbedderUnavailable):
        index.encode_dense(["hello"])
