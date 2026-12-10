from __future__ import annotations

import json
from pathlib import Path
import pytest

from docguru_backend.contracts import (
    PAYLOAD_INDEX_SPECS,
    build_docsearch_prod_contract,
    build_sparse_bm25_vector,
)
from docguru_backend.duckdb_router import DuckDBRouter, TabularQueryAdapter
from docguru_backend.query_service import QueryService
from docguru_backend.qdrant_store import QdrantStore
from docguru_backend.rerank_client import RerankClient, RerankerAdapter


class _Pool:
    class _Acquire:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def fetchrow(self, *_args):
            return {"plan_type": "on_premise", "query_limit_monthly": None,
                    "queries_used_month": 0, "query_month": None, "current_month": None}

        class _Transaction:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

        def transaction(self):
            return self._Transaction()

        async def execute(self, *_args):
            return None

    def acquire(self):
        return self._Acquire()


class _Qdrant:
    embedder = staticmethod(lambda _question: [0.0])

    @staticmethod
    def sparse_query_vectors(_question):
        return [], []

    @staticmethod
    def hybrid_query_rrf(**_kwargs):
        class Result:
            points = []

        return Result()


class _CustomTabular:
    def is_tabular(self, question: str, sources: list[dict]) -> bool:
        return False

    def answer(self, question: str, sources: list[dict]) -> str:
        return "unused"


class _CustomReranker:
    threshold = 0.0

    def __init__(self):
        self.question = None

    def rank(self, question: str, candidates: list[dict]) -> list[dict]:
        self.question = question
        return candidates

    def abstains(self, candidates: list[dict]) -> tuple[bool, float]:
        return True, 0.0


def test_concrete_adapters_satisfy_runtime_protocols():
    assert isinstance(DuckDBRouter(), TabularQueryAdapter)
    assert isinstance(RerankClient(), RerankerAdapter)


@pytest.mark.asyncio
async def test_query_service_accepts_injected_adapters_and_passes_question_to_rank():
    reranker = _CustomReranker()
    tabular = _CustomTabular()
    service = QueryService(_Pool(), _Qdrant(), reranker=reranker, duckdb_router=tabular)

    await service.query(tenant_id="tenant", question="specific question")

    assert reranker.question == "specific question"
    assert service._duckdb is tabular


def test_exported_contract_matches_builder_and_documents_schema():
    contract_path = Path(__file__).parents[1] / "docs/contracts/docsearch_prod_contract.json"
    exported = json.loads(contract_path.read_text(encoding="utf-8"))
    assert exported == build_docsearch_prod_contract()
    assert set(exported["payload_schema"]["properties"]) == {
        "tenant_id", "doc_id", "content_hash", "version", "is_latest",
        "allowed_roles", "file_path", "page_number", "chunk_text", "pageindex_doc_id",
    }
    assert len(exported["payload_indexes"]) == 10 == len(PAYLOAD_INDEX_SPECS)
    assert exported["collection"]["sparse_vectors"]["bm25"]["modifier"] == "idf"
    sparse = exported["sparse_vector_contract"]
    assert sparse["vector_name"] == "bm25" and sparse["modifier"] == "idf"
    assert sparse["indices"] == "list[int] uint32 token IDs"
    assert sparse["values"] == "list[float] term frequencies / weights"


def test_sparse_bm25_vector_deduplicates_token_ids_consistently():
    text = "Tea TEA coffee"
    expected = build_sparse_bm25_vector(text)
    assert expected == build_sparse_bm25_vector("tea tea coffee")
    assert QdrantStore.sparse_query_vectors(text) == expected

    class Client:
        def count(self, *_args, **_kwargs):
            return type("Count", (), {"count": 0})()

        def upsert(self, _collection, *, points, wait):
            self.point = points[0]

        def set_payload(self, *_args, **_kwargs):
            return None

    client = Client()
    store = QdrantStore(
        "http://unused", embedder=lambda _text: [0.0] * 1024, client=client
    )
    store.index_document(
        tenant_id="tenant", doc_id="doc", version=1, content_hash="hash",
        content=text.encode(), filename="doc.txt",
    )
    indexed = client.point.vector["bm25"]
    assert (indexed.indices, indexed.values) == expected

    indices, values = expected
    assert len(indices) == 2
    assert sorted(values) == [1.0, 2.0]
