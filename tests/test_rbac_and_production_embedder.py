"""HTTP contracts for tenant authorization, project documents, and production embeddings."""
import os
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio

from docguru_backend.api import create_app
from docguru_backend.app import create_production_app


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN_SECRET", "test-secret-with-sufficient-entropy")
    url = os.getenv("DATABASE_URL", "postgresql://docguru:docguru_local@localhost:5432/docguru")
    app = create_app(url)
    async with app.router.lifespan_context(app):
        async with app.state.pool.acquire() as connection:
            await connection.execute(
                "TRUNCATE api_keys, tenant_members, users, storage_transactions, "
                "document_versions, documents, tenant_quotas RESTART IDENTITY CASCADE"
            )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as test_client:
            yield app, test_client


async def tenant(client, tenant_id):
    response = await client.post("/v1/tenants", json={"tenant_id": tenant_id, "storage_limit_bytes": 100000})
    assert response.status_code == 201, response.text


async def user(client, email, tenant_id=None):
    payload = {"email": email, "password": "correct horse battery staple"}
    if tenant_id:
        payload["tenant_id"] = tenant_id
    response = await client.post("/v1/auth/signup", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["access_token"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_quota_and_documents_enforce_membership_and_write_roles(client):
    app, http = client
    tenant_id = "rbac-documents"
    await tenant(http, tenant_id)
    owner_token = await user(http, "owner@example.test", tenant_id)
    outsider_token = await user(http, "outsider@example.test")
    async with app.state.pool.acquire() as connection:
        await connection.execute(
            "INSERT INTO tenant_members(tenant_id,email,role) VALUES($1,$2,'viewer')",
            tenant_id, "viewer@example.test",
        )
        await connection.execute(
            "INSERT INTO tenant_members(tenant_id,email,role) VALUES($1,$2,'manager')",
            tenant_id, "manager@example.test",
        )
    viewer_token = await user(http, "viewer@example.test")
    manager_token = await user(http, "manager@example.test")

    path = f"/v1/tenants/{tenant_id}/quota"
    assert (await http.get(path)).status_code == 401
    assert (await http.get(path, headers=auth(outsider_token))).status_code == 403
    assert (await http.get(path, headers=auth(viewer_token))).status_code == 200
    assert (await http.get(path, headers=auth(owner_token))).status_code == 200

    upload_url = f"/v1/tenants/{tenant_id}/documents"
    file = {"file": ("memo.txt", b"hello", "text/plain")}
    data = {"file_id": "memo"}
    assert (await http.post(upload_url, data=data, files=file)).status_code == 401
    assert (await http.post(upload_url, data=data, files=file, headers=auth(viewer_token))).status_code == 403
    assert (await http.post(upload_url, data=data, files=file, headers=auth(manager_token))).status_code == 201
    delete_url = f"{upload_url}/memo"
    assert (await http.delete(delete_url)).status_code == 401
    assert (await http.delete(delete_url, headers=auth(viewer_token))).status_code == 403
    assert (await http.delete(delete_url, headers=auth(manager_token))).status_code == 200


@pytest.mark.asyncio
async def test_api_key_crud_is_owner_admin_only(client):
    app, http = client
    tenant_id = "rbac-api-keys"
    await tenant(http, tenant_id)
    owner_token = await user(http, "owner-keys@example.test", tenant_id)
    async with app.state.pool.acquire() as connection:
        await connection.execute(
            "INSERT INTO tenant_members(tenant_id,email,role) VALUES($1,$2,'manager'),($1,$3,'admin')",
            tenant_id, "manager-keys@example.test", "admin-keys@example.test",
        )
    manager_token = await user(http, "manager-keys@example.test")
    admin_token = await user(http, "admin-keys@example.test")
    collection = f"/v1/tenants/{tenant_id}/api-keys"

    assert (await http.post(collection, json={"scopes": ["query"]})).status_code == 401
    assert (await http.get(collection)).status_code == 401
    assert (await http.post(collection, json={"scopes": ["query"]}, headers=auth(manager_token))).status_code == 403
    created = await http.post(collection, json={"scopes": ["query"]}, headers=auth(owner_token))
    assert created.status_code == 201
    key_id = created.json()["key_id"]
    assert (await http.get(collection, headers=auth(manager_token))).status_code == 403
    assert (await http.get(collection, headers=auth(admin_token))).status_code == 200
    revoke = f"{collection}/{key_id}/revoke"
    assert (await http.post(revoke)).status_code == 401
    assert (await http.post(revoke, headers=auth(manager_token))).status_code == 403
    assert (await http.post(revoke, headers=auth(admin_token))).status_code == 200
    delete = f"{collection}/{key_id}"
    assert (await http.delete(delete)).status_code == 401
    assert (await http.delete(delete, headers=auth(manager_token))).status_code == 403
    assert (await http.delete(delete, headers=auth(owner_token))).status_code == 204


@pytest.mark.asyncio
async def test_documents_can_be_filtered_by_project(client):
    _app, http = client
    tenant_id = "project-documents"
    await tenant(http, tenant_id)
    token = await user(http, "project-owner@example.test", tenant_id)
    upload_url = f"/v1/tenants/{tenant_id}/documents"
    for file_id, project_id in (("one", "project-a"), ("two", "project-b"), ("wide", None)):
        data = {"file_id": file_id}
        if project_id:
            data["project_id"] = project_id
        response = await http.post(
            upload_url, data=data, files={"file": (f"{file_id}.txt", file_id.encode(), "text/plain")},
            headers=auth(token),
        )
        assert response.status_code == 201, response.text
    all_docs = await http.get(upload_url, headers=auth(token))
    assert {item["file_id"] for item in all_docs.json()["documents"]} == {"one", "two", "wide"}
    assert {item["file_id"] for item in (await http.get(upload_url + "?project_id=project-a", headers=auth(token))).json()["documents"]} == {"one"}
    filtered = (await http.get(upload_url + "?project_id=project-a", headers=auth(token))).json()["documents"][0]
    assert filtered["project_id"] == "project-a"


@pytest.mark.asyncio
async def test_query_returns_503_when_no_embedder_is_configured(client):
    app, http = client
    await tenant(http, "query-no-embedder")
    response = await http.post("/v1/query", json={"tenant_id": "query-no-embedder", "question": "hello"})
    assert response.status_code == 503
    assert response.json() == {"error": "EMBEDDER_UNAVAILABLE"}

    app.state.query._qdrant = SimpleNamespace(
        embedder=lambda _text: (_ for _ in ()).throw(OSError("vLLM is unavailable"))
    )
    unavailable = await http.post(
        "/v1/query", json={"tenant_id": "query-no-embedder", "question": "hello"}
    )
    assert unavailable.status_code == 503
    assert unavailable.json() == {"error": "EMBEDDER_UNAVAILABLE"}


def test_production_app_uses_openai_compatible_vllm_embedder(monkeypatch):
    monkeypatch.setenv("VLLM_EMBEDDING_URL", "http://vllm:8000/v1")
    monkeypatch.setenv("VLLM_API_KEY", "secret")
    monkeypatch.setenv("EMBEDDING_MODEL", "custom-bge")
    calls = []

    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return {"data": [{"embedding": [0.1, 0.2]}]}

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setattr("docguru_backend.app.httpx.post", post)
    app = create_production_app()
    assert app.state.qdrant_store.embedder("hello") == [0.1, 0.2]
    assert calls[0][0] == "http://vllm:8000/v1/embeddings"
    assert calls[0][1]["json"] == {"model": "custom-bge", "input": "hello"}
    assert calls[0][1]["headers"] == {"Authorization": "Bearer secret"}
