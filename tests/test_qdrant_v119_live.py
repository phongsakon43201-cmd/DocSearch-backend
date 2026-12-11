"""Live contract tests for the local Qdrant 1.20.3 + PostgreSQL stack."""

from __future__ import annotations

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
async def live_stack(monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN_SECRET", "qdrant-live-tests-secret-with-enough-entropy")
    client = QdrantClient(url=QDRANT_URL)
    if client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)
    store = QdrantStore(
        QDRANT_URL,
        collection=COLLECTION,
        dense_size=len(DENSE),
        embedder=lambda _text: DENSE,
    )
    app = create_app(DATABASE_URL, qdrant_store=store)
    try:
        async with app.router.lifespan_context(app):
            async with app.state.pool.acquire() as connection:
                await connection.execute(
                    "TRUNCATE storage_transactions, document_versions, documents, tenant_quotas RESTART IDENTITY CASCADE"
                )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as api_client:
                yield client, store, api_client
    finally:
        if client.collection_exists(COLLECTION):
            client.delete_collection(COLLECTION)


async def create_tenant(client, tenant_id: str):
    response = await client.post(
        "/v1/tenants", json={"tenant_id": tenant_id, "storage_limit_bytes": 1_000_000}
    )
    assert response.status_code == 201, response.text
    signup = await client.post("/v1/auth/signup", json={
        "email": f"{tenant_id}@example.test", "password": "correct horse battery staple",
        "tenant_id": tenant_id,
    })
    assert signup.status_code == 201, signup.text
    client.headers.update({"Authorization": f"Bearer {signup.json()['access_token']}"})


async def upload(client, tenant_id: str, doc_id: str, content: bytes):
    return await client.post(
        f"/v1/tenants/{tenant_id}/documents",
        data={"file_id": doc_id},
        files={"file": (f"{doc_id}.txt", content, "text/plain")},
    )


def indexed_points(store: QdrantStore, tenant_id: str, doc_id: str):
    return store.client.scroll(
        store.collection,
        scroll_filter=store.document_filter(tenant_id, doc_id),
        with_payload=True,
        with_vectors=True,
        limit=100,
    )[0]


@pytest.mark.asyncio
async def test_live_collection_has_tq4_pinned_vectors_and_all_payload_indexes(live_stack):
    client, store, _app = live_stack
    info = client.get_collection(store.collection)

    assert info.config.params.vectors["dense"].on_disk is True
    assert info.config.params.vectors["dense"].size == 1024
    assert info.config.params.vectors["dense"].datatype is None
    assert info.config.params.sparse_vectors["bm25"].modifier.value == "idf"
    assert info.config.params.vectors["dense"].quantization_config.turbo.bits.value == "bits4"
    assert info.config.params.vectors["dense"].quantization_config.turbo.always_ram is True
    assert info.config.hnsw_config.payload_m == 16
    assert info.config.hnsw_config.m == 0

    schemas = client.get_collection(store.collection).payload_schema
    assert set(schemas) == {
        "tenant_id", "doc_id", "content_hash", "version", "is_latest",
        "allowed_roles", "file_path", "page_number", "chunk_text", "pageindex_doc_id",
    }
    assert schemas["tenant_id"].params.is_tenant is True
    assert schemas["file_path"].params.prefix is True
    assert schemas["chunk_text"].params.tokenizer.value == "whitespace"


@pytest.mark.asyncio
async def test_unchanged_upload_does_not_change_qdrant_points(live_stack):
    _qdrant, store, api_client = live_stack
    await create_tenant(api_client, "unchanged")
    first = await upload(api_client, "unchanged", "report", b"same text")
    before = indexed_points(store, "unchanged", "report")
    retry = await upload(api_client, "unchanged", "report", b"same text")
    after = indexed_points(store, "unchanged", "report")

    assert first.status_code == 201
    assert retry.status_code == 200
    assert retry.json()["action"] == "SKIP_REEMBED"
    assert retry.json()["is_unchanged"] is True
    assert len(before) == len(after) == 1
    assert before[0].id == after[0].id


@pytest.mark.asyncio
async def test_new_version_is_upserted_before_old_version_is_hidden(live_stack):
    _qdrant, store, api_client = live_stack
    await create_tenant(api_client, "versions")
    assert (await upload(api_client, "versions", "policy", b"first version")).status_code == 201
    second = await upload(api_client, "versions", "policy", b"second version")

    assert second.status_code == 201
    points = indexed_points(store, "versions", "policy")
    assert {point.payload["version"] for point in points} == {1, 2}
    assert {point.payload["version"] for point in points if point.payload["is_latest"]} == {2}
    results = store.query_points(
        tenant_id="versions", user_roles=[], dense_vector=DENSE, limit=10
    ).points
    assert [point.payload["version"] for point in results] == [2]


@pytest.mark.asyncio
async def test_query_points_enforces_tenant_role_and_path_filters(live_stack):
    _qdrant, store, _api = live_stack
    for tenant, doc, role, path in (
        ("tenant-a", "public", ["public"], "hr/public/report.txt"),
        ("tenant-a", "restricted", ["finance"], "hr/private/report.txt"),
        ("tenant-b", "other", ["public"], "hr/public/report.txt"),
    ):
        store.index_document(
            tenant_id=tenant,
            doc_id=doc,
            version=1,
            content_hash=f"hash-{tenant}-{doc}",
            content=doc.encode(),
            filename=path,
            allowed_roles=role,
        )

    public = store.query_points(
        tenant_id="tenant-a", user_roles=[], dense_vector=DENSE
    ).points
    assert {point.payload["doc_id"] for point in public} == {"public"}
    employee = store.query_points(
        tenant_id="tenant-a", user_roles=["finance"], dense_vector=DENSE
    ).points
    assert {point.payload["doc_id"] for point in employee} == {"public", "restricted"}
    prefix = store.query_points(
        tenant_id="tenant-a", user_roles=["finance"], dense_vector=DENSE,
        file_path_prefix="/tenant-a/hr/private/",
    ).points
    assert {point.payload["doc_id"] for point in prefix} == {"restricted"}

    hybrid = store.hybrid_search_rrf(
        tenant_id="tenant-a", user_roles=["finance"], dense_vector=DENSE,
        sparse_indices=[1], sparse_values=[1.0],
    ).points
    assert {point.payload["tenant_id"] for point in hybrid} == {"tenant-a"}


@pytest.mark.asyncio
async def test_soft_delete_hides_all_document_versions_immediately(live_stack):
    _qdrant, store, api_client = live_stack
    await create_tenant(api_client, "delete-me")
    await upload(api_client, "delete-me", "memo", b"version one")
    await upload(api_client, "delete-me", "memo", b"version two")

    response = await api_client.delete("/v1/tenants/delete-me/documents/memo")
    points = indexed_points(store, "delete-me", "memo")
    results = store.query_points(
        tenant_id="delete-me", user_roles=[], dense_vector=DENSE
    ).points

    assert response.status_code == 200
    assert all(point.payload["is_latest"] is False for point in points)
    assert results == []
