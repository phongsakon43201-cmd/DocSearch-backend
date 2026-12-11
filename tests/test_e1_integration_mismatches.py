from __future__ import annotations

import hashlib
import pytest
import httpx

from docguru_backend.api import QueryRequest, create_app
from docguru_backend.contracts import build_sparse_bm25_vector
from docguru_backend.duckdb_router import TabularQueryResult
from docguru_backend.query_service import QueryService
from docguru_backend.qdrant_store import DocumentIngestionAdapter, QdrantStore
from docguru_backend.rerank_client import RerankClient


class _Pool:
    logged_answers = []

    class _Connection:
        async def fetchrow(self, query, *args):
            if "INSERT INTO chat_history" in query:
                _Pool.logged_answers.append(args[4])
                return {"id": 1}
            return {
                "plan_type": "on_premise", "query_limit_monthly": None,
                "queries_used_month": 0, "query_month": None, "current_month": None,
            }

        class _Transaction:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

        def transaction(self):
            return self._Transaction()

        async def execute(self, *_args):
            return None

    class _Acquire:
        async def __aenter__(self):
            return _Pool._Connection()

        async def __aexit__(self, *_args):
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
            points = [type("Point", (), {"score": 0.8, "payload": {
                "chunk_text": "retrieved", "file_path": "/tenant/report.csv",
            }})()]

        return Result()


class _Tabular:
    def is_tabular(self, _question, _sources):
        return True

    def answer(self, _question, _sources):
        return TabularQueryResult(
            answer_text="2 rows",
            a2ui_blocks=[{"type": "table", "columns": ["name"], "rows": [["A"]]}],
        )


def _token_id(token: str) -> int:
    return int.from_bytes(hashlib.sha1(token.encode("utf-8")).digest()[:4], "big")


def test_thai_bm25_queries_use_injected_pretokenizer():
    tokens = {"นโยบายภาษี": ["นโยบาย", "ภาษี"]}
    pretokenize = lambda text: tokens[text]
    expected = (sorted([_token_id("นโยบาย"), _token_id("ภาษี")]), [1.0, 1.0])

    assert build_sparse_bm25_vector("นโยบายภาษี", pretokenize=pretokenize) == expected
    store = QdrantStore("http://unused", pretokenize=pretokenize)
    assert store.sparse_query_vectors("นโยบายภาษี") == expected


def test_qdrant_store_uses_ingestion_adapter_and_tokenizer_for_indexing():
    class Router:
        def __init__(self):
            self.calls = []

        def parse(self, filename, content):
            self.calls.append((filename, content))
            return "นโยบายภาษี"

    class Client:
        def count(self, *_args, **_kwargs):
            return type("Count", (), {"count": 0})()

        def upsert(self, _collection, *, points, wait):
            self.point = points[0]

        def set_payload(self, *_args, **_kwargs):
            return None

    router = Router()
    assert isinstance(router, DocumentIngestionAdapter)
    client = Client()
    tokenizer = lambda _text: ["นโยบาย", "ภาษี"]
    store = QdrantStore(
        "http://unused", embedder=lambda _text: [0.0] * 1024, client=client,
        ingestion_adapter=router, pretokenize=tokenizer,
    )

    assert store.index_document(
        tenant_id="tenant", doc_id="doc", version=1, content_hash="hash",
        content=b"binary pdf", filename="report.pdf",
    )

    assert router.calls == [("report.pdf", b"binary pdf")]
    assert client.point.vector["bm25"].indices == sorted([_token_id("นโยบาย"), _token_id("ภาษี")])


def test_qdrant_store_only_uses_utf8_fallback_for_plain_text():
    class Client:
        def count(self, *_args, **_kwargs):
            return type("Count", (), {"count": 0})()

        def upsert(self, *_args, **_kwargs):
            return None

        def set_payload(self, *_args, **_kwargs):
            return None

    store = QdrantStore("http://unused", embedder=lambda _text: [0.0] * 1024, client=Client())
    with pytest.raises(RuntimeError, match="DocumentIngestionAdapter"):
        store.index_document(
            tenant_id="tenant", doc_id="pdf", version=1, content_hash="hash",
            content=b"not text", filename="report.pdf",
        )


@pytest.mark.asyncio
async def test_tabular_query_result_returns_a2ui_blocks_and_logs_answer_text():
    _Pool.logged_answers.clear()
    response = await QueryService(_Pool(), _Qdrant(), duckdb_router=_Tabular()).query(
        tenant_id="tenant", question="count rows",
    )

    assert response["answer"] == "2 rows"
    assert response["a2ui_blocks"] == [
        {"type": "table", "columns": ["name"], "rows": [["A"]]}
    ]
    assert response["threshold"] == 0.30
    assert _Pool.logged_answers == ["2 rows"]


@pytest.mark.asyncio
async def test_query_endpoint_preserves_common_fields_and_returns_structured_blocks():
    app = create_app("postgresql://unused")

    class QueryStub:
        async def query(self, **_kwargs):
            return {
                "answer": "2 rows", "abstained": False, "top_score": 0.8,
                "threshold": 0.3, "sources": [{"chunk_text": "data"}],
                "a2ui_blocks": [{"type": "echarts", "option": {"series": []}}],
            }

    app.state.query = QueryStub()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/v1/query", json={
            "tenant_id": "tenant", "question": "count rows",
        })

    assert response.status_code == 200
    assert response.json() == {
        "answer": "2 rows", "abstained": False, "top_score": 0.8,
        "threshold": 0.3, "sources": [{"chunk_text": "data"}],
        "a2ui_blocks": [{"type": "echarts", "option": {"series": []}}],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_result, expected_answer", [
    ("legacy text", "legacy text"),
    ({"rows": [["A"]]}, {"rows": [["A"]]}),
])
async def test_tabular_query_keeps_legacy_string_and_dict_results(legacy_result, expected_answer):
    class LegacyTabular:
        def is_tabular(self, _question, _sources):
            return True

        def answer(self, _question, _sources):
            return legacy_result

    response = await QueryService(_Pool(), _Qdrant(), duckdb_router=LegacyTabular()).query(
        tenant_id="tenant", question="count rows",
    )

    assert response["answer"] == expected_answer
    assert "a2ui_blocks" not in response


@pytest.mark.asyncio
async def test_deterministic_csv_query_without_llm_returns_http_sources_and_table_blocks(
    tmp_path, monkeypatch,
):
    from docguru_ai import llm, tables
    from docguru_ai.adapters import E1RerankerAdapter, E1TabularQueryAdapter

    monkeypatch.setenv("EMBEDDER_MODE", "deterministic")
    monkeypatch.setattr(llm, "available", lambda: False)
    monkeypatch.setattr(tables.settings, "data_dir", tmp_path)
    csv_path = tmp_path / "staff.csv"
    csv_path.write_text("name,department\nNok,HR\nMali,Finance\n", encoding="utf-8")
    names, _ = tables.load_tabular(csv_path, "csv-http-local")
    tables.register(names, "csv-http-local", csv_path.name, ["*"])

    class RetrievedCSV:
        embedder = staticmethod(lambda _question: [0.0])

        @staticmethod
        def sparse_query_vectors(_question):
            return [], []

        @staticmethod
        def hybrid_query_rrf(**_kwargs):
            point = type("Point", (), {
                "score": 0.9,
                "payload": {
                    "chunk_text": "name: Nok, department: HR",
                    "doc_id": "csv-http-local",
                    "file_path": str(csv_path),
                    "source": "staff.csv",
                    "retrieval_score": 0.9,
                },
            })()
            return type("Result", (), {"points": [point]})()

    app = create_app("postgresql://unused")
    app.state.query = QueryService(
        _Pool(), RetrievedCSV(), reranker=E1RerankerAdapter(threshold=0.3),
        duckdb_router=E1TabularQueryAdapter(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/v1/query", json={
            "tenant_id": "tenant", "question": "show staff rows",
        })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["abstained"] is False
    assert body["sources"][0]["doc_id"] == "csv-http-local"
    assert body["sources"][0]["source"] == "staff.csv"
    assert {tuple(row) for block in body["a2ui_blocks"] if block["type"] == "table"
            for row in block["rows"]} == {("Nok", "HR"), ("Mali", "Finance")}
    assert "Nok" in body["answer"] and "Mali" in body["answer"]


@pytest.mark.asyncio
async def test_thai_query_below_threshold_abstains_without_sources_or_citations():
    from docguru_ai.adapters import E1RerankerAdapter

    class WeakThaiMatch:
        embedder = staticmethod(lambda _question: [0.0])

        @staticmethod
        def sparse_query_vectors(_question):
            return [], []

        @staticmethod
        def hybrid_query_rrf(**_kwargs):
            point = type("Point", (), {
                "score": 0.2,
                "payload": {"chunk_text": "ข้อมูลที่ไม่เกี่ยวข้อง", "doc_id": "thai-doc"},
            })()
            return type("Result", (), {"points": [point]})()

    response = await QueryService(
        _Pool(), WeakThaiMatch(),
        reranker=E1RerankerAdapter(threshold=0.3, scorer=lambda _pairs: [0.2]),
    ).query(tenant_id="tenant", question="นโยบายลาพักร้อนมีอะไรบ้าง")

    assert response["abstained"] is True
    assert response["answer"] == "ไม่พบในเอกสาร"
    assert response["sources"] == []
    assert response["top_score"] < response["threshold"]


def test_reranker_default_abstention_threshold_is_calibrated():
    assert RerankClient().threshold == 0.30
