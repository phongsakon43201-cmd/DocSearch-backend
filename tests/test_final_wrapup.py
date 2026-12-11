from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import httpx

from docguru_backend.query_service import (
    AnswerGeneratorAdapter, GeneratedAnswer, QueryService,
)
from docguru_backend.line_webhook_service import ReceiptInspectorAdapter, StubReceiptInspectorAdapter
from docguru_backend.storage_service import StorageService
from docguru_backend.api import create_app


class Pool:
    class Connection:
        async def fetchrow(self, query, *args):
            if "SELECT plan_type" in query:
                return {"plan_type": "on_premise", "query_limit_monthly": None,
                        "queries_used_month": 0, "query_month": None, "current_month": None}
            return {"id": 1}
        class Tx:
            async def __aenter__(self): return self
            async def __aexit__(self, *_args): return None
        def transaction(self): return self.Tx()
        async def execute(self, *_args): return None
    class Acquire:
        async def __aenter__(self): return Pool.Connection()
        async def __aexit__(self, *_args): return None
    def acquire(self): return self.Acquire()


class Qdrant:
    embedder = staticmethod(lambda _question: [0.0])
    @staticmethod
    def sparse_query_vectors(_question): return [], []
    @staticmethod
    def hybrid_query_rrf(**_kwargs):
        return type("Result", (), {"points": [type("Point", (), {
            "score": 0.8, "payload": {"chunk_text": "policy text"}
        })()]})()


class Reranker:
    threshold = 0.30
    def __init__(self, abstained=False): self.abstained = abstained
    def rank(self, _question, candidates): return candidates
    def abstains(self, _candidates): return self.abstained, 0.8


class Generator:
    def __init__(self): self.calls = []
    def generate(self, question, ranked_chunks, *, system_prompt=None, answer_language=None):
        self.calls.append((question, ranked_chunks, system_prompt, answer_language))
        return GeneratedAnswer("generated answer", [{"type": "table", "rows": [["x"]]}])


@pytest.mark.asyncio
async def test_answer_generator_runs_after_gate_and_returns_blocks_and_project_settings():
    generator = Generator()
    assert isinstance(generator, AnswerGeneratorAdapter)
    service = QueryService(Pool(), Qdrant(), reranker=Reranker(), answer_generator=generator)
    result = await service.query(tenant_id="t", question="Q", system_prompt="Use policy", answer_language="th")
    assert result["answer"] == "generated answer"
    assert result["a2ui_blocks"] == [{"type": "table", "rows": [["x"]]}]
    assert generator.calls[0][0] == "Q"
    assert generator.calls[0][2:] == ("Use policy", "th")


@pytest.mark.asyncio
async def test_abstention_skips_answer_generator_and_fallback_returns_top_chunk():
    generator = Generator()
    abstained = await QueryService(Pool(), Qdrant(), reranker=Reranker(True), answer_generator=generator).query(
        tenant_id="t", question="Q")
    assert abstained["abstained"] is True
    assert generator.calls == []
    fallback = await QueryService(Pool(), Qdrant(), reranker=Reranker()).query(tenant_id="t", question="Q")
    assert fallback["answer"] == "policy text"


@pytest.mark.asyncio
async def test_line_inspector_contract_accepts_submitter_identity():
    assert isinstance(StubReceiptInspectorAdapter(), ReceiptInspectorAdapter)
    result = await StubReceiptInspectorAdapter().inspect(
        tenant_id="t", message_id="m", media_type="file", content=b"x", content_hash="h",
        submitted_by="U123")
    assert result["submitted_by"] == "U123"


def test_pst_manifest_attachments_exist_and_are_pdf():
    for folder in (
        Path("docs/contracts/fixtures/pst_extractor_mock"),
        Path("tests/contracts/e2/fixtures/pst_extractor_mock"),
    ):
        manifest = json.loads((folder / "pst_manifest.json").read_text(encoding="utf-8"))
        attachment = folder / manifest[0]["attachments"][0]
        assert attachment.is_file()
        assert attachment.read_bytes().startswith(b"%PDF-")


@pytest.mark.asyncio
async def test_healthz_and_readyz_report_live_and_ready_states():
    from docguru_backend.app import create_production_app
    app = create_production_app()
    class PoolStub:
        async def fetchval(self, _query): return 1
    class QdrantClientStub:
        def collection_exists(self, _collection): return True
    class StoreStub:
        client = QdrantClientStub()
        collection = "docsearch_prod"
    class ValkeyStub:
        async def ping(self): return True
    app.state.pool = PoolStub()
    app.state.qdrant_store = StoreStub()
    app.state.owned_valkey = ValkeyStub()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        health = await client.get("/healthz")
        ready = await client.get("/readyz")
    assert health.status_code == 200 and health.json() == {"status": "ok"}
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "dependencies": {
        "postgres": "ok", "qdrant": "ok", "valkey": "ok"}}


@pytest.mark.asyncio
async def test_quota_endpoint_returns_plan_metering_and_storage_units(monkeypatch):
    from contextlib import asynccontextmanager
    from docguru_backend.auth_service import issue_token

    monkeypatch.setenv("AUTH_TOKEN_SECRET", "final-wrapup-secret-with-enough-entropy")
    app = create_app("postgresql://unused")
    expected = {"plan_type": "on_prem_dgx", "queries_used_monthly": 0,
                "query_limit_monthly": None, "storage_used_bytes": 12,
                "storage_limit_bytes": 100, "storage_used_gb": 12 / 1024**3,
                "storage_limit_gb": 100 / 1024**3, "transactions": [], "versions": []}
    class Storage:
        async def get_quota(self, _tenant_id): return expected
    class Connection:
        async def fetchrow(self, query, *_args):
            if "FROM users" in query:
                return {"user_id": "00000000-0000-0000-0000-000000000001", "email": "owner@example.test"}
            return {"role": "owner"}
        async def fetchval(self, *_args): return True
    class Pool:
        @asynccontextmanager
        async def acquire(self): yield Connection()
    app.state.storage = Storage()
    app.state.pool = Pool()
    token = issue_token("00000000-0000-0000-0000-000000000001", "owner@example.test")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/v1/tenants/t/quota", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json() == expected


@pytest.mark.asyncio
async def test_quota_service_maps_plan_and_includes_monthly_and_storage_units():
    class DBConnection:
        async def fetchrow(self, *_args):
            return {"tenant_id": "t", "plan_type": "cloud", "query_limit_monthly": 500,
                    "queries_used_month": 7, "query_month": "2026-12-01",
                    "current_month": "2026-12-01", "storage_limit_bytes": 2 * 1024**3,
                    "storage_used_bytes": 512 * 1024**2}
        async def fetch(self, *_args): return []
    class DBPool:
        class Acquire:
            async def __aenter__(self): return DBConnection()
            async def __aexit__(self, *_args): return None
        def acquire(self): return self.Acquire()
    quota = await StorageService(DBPool()).get_quota("t")
    assert quota["plan_type"] == "cloud_saas"
    assert quota["queries_used_monthly"] == 7
    assert quota["query_limit_monthly"] == 500
    assert quota["storage_used_gb"] == 0.5
    assert quota["storage_limit_gb"] == 2


def test_e1_receipt_inspector_uses_submitter_and_falls_back_to_message_id(monkeypatch):
    from docguru_ai import receipts
    from docguru_ai.adapters import E1ReceiptInspectorAdapter
    seen = []
    monkeypatch.setattr(receipts, "check", lambda *args: (seen.append(args) or {"status": "ok"}))
    adapter = E1ReceiptInspectorAdapter()
    asyncio.run(adapter.inspect(tenant_id="t", message_id="m", media_type="image", content=b"x",
                                content_hash="h", submitted_by="U123"))
    asyncio.run(adapter.inspect(tenant_id="t", message_id="m2", media_type="image", content=b"x",
                                content_hash="h"))
    assert seen[0][1:3] == ("U123", "U123")
    assert seen[1][1:3] == ("line:m2", "line:m2")

