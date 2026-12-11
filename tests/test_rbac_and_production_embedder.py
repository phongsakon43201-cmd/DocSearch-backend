"""HTTP contracts for tenant authorization, project documents, and production embeddings."""
import os
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from qdrant_client import QdrantClient

from docguru_backend.api import create_app
from docguru_backend.app import create_production_app
from docguru_backend.embeddings import (
    EmbedderUnavailable,
    deterministic_dense_embedding,
)
from docguru_backend.query_service import GeneratedAnswer, QueryService
from docguru_backend.qdrant_store import QdrantStore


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


@pytest.mark.asyncio
async def test_upload_returns_503_and_rolls_back_quota_when_embedder_is_unavailable(client):
    app, http = client
    tenant_id = "upload-no-embedder"
    await tenant(http, tenant_id)
    token = await user(http, "upload-no-embedder@example.test", tenant_id)

    class UnavailableStore:
        def is_unchanged(self, *_args):
            return False

        def index_document(self, **_kwargs):
            raise ModuleNotFoundError("No module named FlagEmbedding", name="FlagEmbedding")

    app.state.storage._qdrant_store = UnavailableStore()
    response = await http.post(
        f"/v1/tenants/{tenant_id}/documents",
        data={"file_id": "memo"},
        files={"file": ("memo.txt", b"hello", "text/plain")},
        headers=auth(token),
    )

    assert response.status_code == 503
    assert response.json() == {"error": "EMBEDDER_UNAVAILABLE"}
    async with app.state.pool.acquire() as connection:
        assert await connection.fetchval(
            "SELECT count(*) FROM documents WHERE tenant_id=$1", tenant_id
        ) == 0
        assert await connection.fetchval(
            "SELECT count(*) FROM document_versions WHERE tenant_id=$1", tenant_id
        ) == 0
    quota = (await http.get(f"/v1/tenants/{tenant_id}/quota", headers=auth(token))).json()
    assert quota["storage_used_bytes"] == 0
    assert quota["transactions"] == []


@pytest.mark.asyncio
async def test_upload_does_not_misreport_parser_module_error_as_embedder_unavailable(client):
    app, http = client
    tenant_id = "upload-parser-error"
    await tenant(http, tenant_id)
    token = await user(http, "upload-parser-error@example.test", tenant_id)

    class MissingParserStore:
        def index_document(self, **_kwargs):
            raise ModuleNotFoundError("No module named markitdown", name="markitdown")

    app.state.storage._qdrant_store = MissingParserStore()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
    ) as nonraising_client:
        response = await nonraising_client.post(
            f"/v1/tenants/{tenant_id}/documents",
            data={"file_id": "memo"},
            files={"file": ("memo.docx", b"hello", "text/plain")},
            headers=auth(token),
        )

    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    async with app.state.pool.acquire() as connection:
        assert await connection.fetchval(
            "SELECT count(*) FROM documents WHERE tenant_id=$1", tenant_id
        ) == 0


@pytest.mark.asyncio
async def test_deterministic_mode_supports_local_upload_query_and_quota_lifecycle(client):
    app, http = client
    tenant_id = "deterministic-lifecycle"
    await tenant(http, tenant_id)
    token = await user(http, "deterministic-lifecycle@example.test", tenant_id)

    store = QdrantStore(
        ":memory:", collection="deterministic-test", client=QdrantClient(":memory:"),
        embedder=deterministic_dense_embedding,
    )
    store.initialize()
    app.state.storage._qdrant_store = store

    class Reranker:
        threshold = 0.3

        def rank(self, _question, candidates):
            return [{**candidate, "score": 0.8} for candidate in candidates]

        def abstains(self, candidates):
            score = candidates[0]["score"] if candidates else 0.0
            return score < self.threshold, score

    class AnswerGenerator:
        def generate(self, _question, _candidates, **_kwargs):
            return GeneratedAnswer("พบข้อมูลในคู่มือ", [{"type": "markdown", "content": "พบข้อมูลในคู่มือ"}])

    app.state.query = QueryService(
        app.state.pool, store, reranker=Reranker(), answer_generator=AnswerGenerator()
    )
    upload_url = f"/v1/tenants/{tenant_id}/documents"
    payload = "คู่มือพนักงาน: วันลาพักร้อน 12 วันต่อปี"
    upload_args = {
        "data": {"file_id": "handbook", "project_id": "hr"},
        "files": {"file": ("handbook.txt", payload.encode(), "text/plain")},
        "headers": auth(token),
    }
    first = await http.post(upload_url, **upload_args)
    assert first.status_code == 201, first.text
    assert (await http.post(upload_url, **upload_args)).status_code == 200
    project_docs = await http.get(upload_url + "?project_id=hr", headers=auth(token))
    assert [doc["file_id"] for doc in project_docs.json()["documents"]] == ["handbook"]

    query = await http.post("/v1/query", json={
        "tenant_id": tenant_id, "question": "วันลาพักร้อนมีกี่วัน?", "threshold": 0.3,
    })
    assert query.status_code == 200, query.text
    assert query.json()["sources"][0]["doc_id"] == "handbook"
    assert query.json()["a2ui_blocks"][0]["type"] == "markdown"

    abstained = await http.post("/v1/query", json={
        "tenant_id": tenant_id, "question": "คำถามที่ไม่เกี่ยวข้อง", "threshold": 1.0,
    })
    assert abstained.status_code == 200, abstained.text
    assert abstained.json()["abstained"] is True
    assert abstained.json()["answer"] == "ไม่พบในเอกสาร"

    deleted = await http.delete(f"{upload_url}/handbook", headers=auth(token))
    assert deleted.json() == {"deleted": True, "refunded_bytes": len(payload.encode())}
    quota = (await http.get(f"/v1/tenants/{tenant_id}/quota", headers=auth(token))).json()
    assert quota["storage_used_bytes"] == 0
    assert [entry["kind"] for entry in quota["transactions"]] == ["CHARGE", "REFUND"]


def test_production_app_uses_openai_compatible_vllm_embedder(monkeypatch):
    monkeypatch.setenv("EMBEDDER_MODE", "vllm")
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


def test_deterministic_mode_wires_cpu_embedder_into_upload_and_query(monkeypatch):
    monkeypatch.setenv("EMBEDDER_MODE", "deterministic")
    monkeypatch.delenv("VLLM_EMBEDDING_URL", raising=False)
    app = create_production_app()

    assert app.state.qdrant_store.embedder is deterministic_dense_embedding
    assert app.state.qdrant_store.ingestion_adapter.embedder is deterministic_dense_embedding
    vector = app.state.qdrant_store.embedder("คู่มือพนักงานวันลาพักร้อน")
    assert len(vector) == 1024
    assert vector == deterministic_dense_embedding("คู่มือพนักงานวันลาพักร้อน")
    assert any(value != 0.0 for value in vector)


def test_default_vllm_mode_fails_closed_without_embedding_url(monkeypatch):
    monkeypatch.setenv("EMBEDDER_MODE", "vllm")
    monkeypatch.delenv("VLLM_EMBEDDING_URL", raising=False)
    app = create_production_app()

    assert app.state.qdrant_store.embedder is None
    assert app.state.qdrant_store.ingestion_adapter.embedder is None


def test_qdrant_store_maps_unreachable_http_embedder_to_unavailable():
    from docguru_backend.qdrant_store import QdrantStore

    class Client:
        pass

    def unavailable(_text):
        raise OSError("connection refused")

    store = QdrantStore("http://unused", client=Client(), embedder=unavailable)
    store.is_unchanged = lambda *_args: False
    store.client.upsert = lambda *_args, **_kwargs: None

    with pytest.raises(EmbedderUnavailable):
        store.index_document(
            tenant_id="tenant", doc_id="memo", version=1, content_hash="hash",
            content=b"body", filename="memo.txt",
        )
