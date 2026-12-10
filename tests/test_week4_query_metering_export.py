"""Week 4 live contracts for PostgreSQL 17, Qdrant 1.20.3, and DuckDB."""

from __future__ import annotations

import asyncio
import csv
import io
import os

import httpx
import pytest
import pytest_asyncio
from qdrant_client import QdrantClient

from docguru_backend.api import create_app
from docguru_backend.qdrant_store import QdrantStore


QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://docguru:docguru_local@localhost:5432/docguru"
)
COLLECTION = "docsearch_prod"
DENSE = [1.0, *([0.0] * 1023)]


@pytest_asyncio.fixture
async def live_stack():
    client = QdrantClient(url=QDRANT_URL)
    if client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)
    store = QdrantStore(
        QDRANT_URL, collection=COLLECTION, dense_size=len(DENSE),
        embedder=lambda _text: DENSE,
    )
    app = create_app(DATABASE_URL, qdrant_store=store, rerank_threshold=0.0)
    try:
        async with app.router.lifespan_context(app):
            async with app.state.pool.acquire() as connection:
                await connection.execute(
                    "TRUNCATE chat_history, storage_transactions, document_versions, documents, tenant_quotas RESTART IDENTITY CASCADE"
                )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as api:
                yield client, store, app, api
    finally:
        if client.collection_exists(COLLECTION):
            client.delete_collection(COLLECTION)


async def tenant(api, tenant_id, *, plan="cloud", limit=None):
    response = await api.post("/v1/tenants", json={
        "tenant_id": tenant_id,
        "storage_limit_bytes": 1_000_000,
        "plan_type": plan,
        "query_limit_monthly": limit,
    })
    assert response.status_code == 201, response.text


def index(store, tenant_id, doc_id, text, *, version=1, latest=True,
          roles=("public",), filename="source.txt"):
    store.index_document(
        tenant_id=tenant_id, doc_id=doc_id, version=version,
        content_hash=f"hash-{tenant_id}-{doc_id}-{version}", content=text.encode(),
        filename=filename, allowed_roles=roles,
    )
    if not latest:
        store.client.set_payload(
            store.collection, payload={"is_latest": False},
            points=store.document_filter(tenant_id, doc_id), wait=True,
        )


@pytest.mark.asyncio
async def test_query_uses_hybrid_rrf_and_hard_isolates_tenant_role_and_latest(live_stack):
    _client, store, _app, api = live_stack
    await tenant(api, "query-a")
    await tenant(api, "query-b")
    index(store, "query-a", "public", "visible public policy")
    index(store, "query-a", "finance", "secret finance policy", roles=("finance",))
    index(store, "query-a", "old", "old archived policy", version=1, latest=False)
    index(store, "query-a", "old", "current new policy", version=2)
    index(store, "query-b", "other", "other tenant policy")

    response = await api.post("/v1/query", json={
        "tenant_id": "query-a", "question": "policy", "user_roles": [],
    })
    assert response.status_code == 200, response.text
    sources = response.json()["sources"]
    assert {source["doc_id"] for source in sources} == {"public", "old"}
    assert all(source["tenant_id"] == "query-a" for source in sources)
    assert all(source["is_latest"] is True for source in sources)
    assert not any(source["allowed_roles"] == ["finance"] for source in sources)


@pytest.mark.asyncio
async def test_affinity_header_is_forwarded_to_qdrant_query_points(live_stack):
    _client, store, _app, api = live_stack
    await tenant(api, "affinity")
    index(store, "affinity", "memo", "session affinity")
    observed = []
    http_client = store.client._client.openapi_client.search_api.api_client._client
    http_client.event_hooks["request"].append(
        lambda request: observed.append(dict(request.headers))
    )
    result = await api.post("/v1/query", json={
        "tenant_id": "affinity", "question": "affinity", "session_id": "sess-7",
        "user_id": "user-9",
    })
    assert result.status_code == 200
    assert observed
    assert observed[-1]["x-qdrant-route-affinity"] == "sess-7"
    observed.clear()
    result = await api.post("/v1/query", json={
        "tenant_id": "affinity", "question": "affinity", "user_id": "user-9",
    })
    assert result.status_code == 200
    assert observed[-1]["x-qdrant-route-affinity"] == "user-9"


@pytest.mark.asyncio
async def test_tabular_sources_route_through_duckdb(live_stack):
    _client, store, _app, api = live_stack
    await tenant(api, "tabular")
    index(store, "tabular", "sales", "month,product,revenue\nJanuary,tea,42",
          filename="sales.csv")
    response = await api.post("/v1/query", json={
        "tenant_id": "tabular", "question": "January tea", "user_id": "alice",
    })
    assert response.status_code == 200, response.text
    assert "January,tea,42" in response.json()["answer"]
    assert response.json()["sources"]


@pytest.mark.asyncio
async def test_abstention_contract_is_logged_and_debited(live_stack):
    _client, store, app, api = live_stack
    await tenant(api, "abstain", limit=2)
    app.state.query._reranker.threshold = 1.0
    index(store, "abstain", "memo", "weakly related result")
    response = await api.post("/v1/query", json={
        "tenant_id": "abstain", "question": "unmatched question", "user_id": "alice",
    })
    assert response.status_code == 200
    assert response.json() == {
        "answer": "ไม่พบในเอกสาร", "abstained": True,
        "top_score": response.json()["top_score"], "threshold": 1.0, "sources": [],
    }
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow(
            "SELECT abstained, answer FROM chat_history WHERE tenant_id='abstain'"
        )
        quota = await connection.fetchval(
            "SELECT queries_used_month FROM tenant_quotas WHERE tenant_id='abstain'"
        )
    assert row["abstained"] is True
    assert row["answer"] == "ไม่พบในเอกสาร"
    assert quota == 1


@pytest.mark.asyncio
async def test_cloud_quota_serializes_concurrent_final_queries_and_on_prem_is_unlimited(live_stack):
    _client, store, _app, api = live_stack
    await tenant(api, "cloud-last", limit=1)
    await tenant(api, "on-prem", plan="on_premise", limit=None)
    index(store, "cloud-last", "memo", "last query")
    index(store, "on-prem", "memo", "unlimited query")
    requests = [api.post("/v1/query", json={
        "tenant_id": "cloud-last", "question": "query", "user_id": f"u{i}"
    }) for i in range(2)]
    responses = await asyncio.gather(*requests)
    assert sorted(response.status_code for response in responses) == [200, 429]
    for _ in range(3):
        response = await api.post("/v1/query", json={
            "tenant_id": "on-prem", "question": "query", "user_id": "onprem-user"
        })
        assert response.status_code == 200


@pytest.mark.asyncio
async def test_internal_qdrant_failure_does_not_debit_query(live_stack, monkeypatch):
    _client, store, app, api = live_stack
    await tenant(api, "failure", limit=2)

    def fail(**_kwargs):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(store, "hybrid_query_rrf", fail)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as error_client:
        response = await error_client.post("/v1/query", json={
            "tenant_id": "failure", "question": "query",
        })
    assert response.status_code == 500
    async with app.state.pool.acquire() as connection:
        count = await connection.fetchval(
            "SELECT queries_used_month FROM tenant_quotas WHERE tenant_id='failure'"
        )
    assert count == 0


@pytest.mark.asyncio
async def test_exhausted_precheck_skips_qdrant_and_month_rollover_resets_usage(live_stack, monkeypatch):
    _client, store, app, api = live_stack
    await tenant(api, "quota-zero", limit=0)
    index(store, "quota-zero", "memo", "available")
    calls = []
    original = store.hybrid_query_rrf

    def capture(**kwargs):
        calls.append(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(store, "hybrid_query_rrf", capture)
    exhausted = await api.post("/v1/query", json={
        "tenant_id": "quota-zero", "question": "query",
    })
    assert exhausted.status_code == 429
    assert calls == []

    await tenant(api, "quota-month", limit=1)
    index(store, "quota-month", "memo", "month rollover")
    async with app.state.pool.acquire() as connection:
        await connection.execute(
            "UPDATE tenant_quotas SET queries_used_month=1, query_month=date_trunc('month', now())::date - INTERVAL '1 month' WHERE tenant_id='quota-month'"
        )
    reset = await api.post("/v1/query", json={
        "tenant_id": "quota-month", "question": "rollover",
    })
    assert reset.status_code == 200
    async with app.state.pool.acquire() as connection:
        used = await connection.fetchval(
            "SELECT queries_used_month FROM tenant_quotas WHERE tenant_id='quota-month'"
        )
    assert used == 1


@pytest.mark.asyncio
async def test_csv_export_streams_filters_pages_preserves_thai_and_neutralizes_formulas(live_stack):
    _client, _store, app, api = live_stack
    await tenant(api, "export", plan="on_premise")
    async with app.state.pool.acquire() as connection:
        await connection.execute(
            """INSERT INTO chat_history (tenant_id, question, answer, dislike, created_at)
               VALUES ('export','=1+1','สวัสดี',FALSE,'2026-01-01T12:00:00Z'),
                      ('export','+SUM(A1)','@cmd',TRUE,'2026-02-01T12:00:00Z'),
                      ('export','-2','=danger',TRUE,'2026-03-01T12:00:00Z')"""
        )
    response = await api.get(
        "/v1/tenants/export/chat-logs/export?start_date=2026-02-01&end_date=2026-03-01&dislike=true&limit=1&offset=1"
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows == [["Date", "Dislike", "Question", "Answer"],
                    ["2026-03-01T12:00:00+00:00", "True", "'-2", "'=danger"]]
    all_logs = await api.get("/v1/tenants/export/chat-logs/export")
    content = all_logs.content.decode("utf-8-sig")
    assert "'=1+1" in content and "'+SUM(A1)" in content and "'@cmd" in content
    assert "สวัสดี" in content
