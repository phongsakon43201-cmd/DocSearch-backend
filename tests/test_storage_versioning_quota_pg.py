import asyncio
import os
import uuid

import httpx
import pytest
import pytest_asyncio

from docguru_backend.api import create_app


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN_SECRET", "storage-tests-secret-with-enough-entropy")
    database_url = os.getenv(
        "DATABASE_URL", "postgresql://docguru:docguru_local@localhost:5432/docguru"
    )
    app = create_app(database_url)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as test_client:
            async with app.state.pool.acquire() as connection:
                await connection.execute(
                    "TRUNCATE storage_transactions, document_versions, documents, tenant_quotas RESTART IDENTITY CASCADE"
                )
            yield test_client


async def create_tenant(client: httpx.AsyncClient, tenant_id: str, limit: int = 1_000_000):
    response = await client.post(
        "/v1/tenants", json={"tenant_id": tenant_id, "storage_limit_bytes": limit}
    )
    assert response.status_code == 201, response.text
    signup = await client.post("/v1/auth/signup", json={
        "email": f"{tenant_id}@example.test", "password": "correct horse battery staple",
        "tenant_id": tenant_id,
    })
    assert signup.status_code == 201, signup.text
    client.headers.update({"Authorization": f"Bearer {signup.json()['access_token']}"})
    return response.json()


async def upload(client, tenant_id, file_id, filename, content):
    return await client.post(
        f"/v1/tenants/{tenant_id}/documents",
        data={"file_id": file_id},
        files={"file": (filename, content, "application/octet-stream")},
    )


@pytest.mark.asyncio
async def test_upload_v1_charges_quota_and_records_transaction(client):
    await create_tenant(client, "upload-v1")
    response = await upload(client, "upload-v1", "report", "report.txt", b"first")
    assert response.status_code == 201
    assert response.json()["action"] == "EMBED_REQUIRED"
    assert response.json()["version"] == 1
    quota = (await client.get("/v1/tenants/upload-v1/quota")).json()
    assert quota["storage_used_bytes"] == 5
    assert quota["transactions"] == [{"amount_bytes": 5, "kind": "CHARGE"}]


@pytest.mark.asyncio
async def test_identical_active_sha256_skips_embedding_without_quota_delta(client):
    await create_tenant(client, "same-content")
    await upload(client, "same-content", "report", "report.txt", b"same")
    response = await upload(client, "same-content", "report", "report.txt", b"same")
    assert response.status_code == 200
    assert response.json()["action"] == "SKIP_REEMBED"
    assert response.json()["version"] == 1
    quota = (await client.get("/v1/tenants/same-content/quota")).json()
    assert quota["storage_used_bytes"] == 4
    assert len(quota["transactions"]) == 1


@pytest.mark.asyncio
async def test_changed_upload_creates_version_and_charges_size_delta(client):
    await create_tenant(client, "changed-content")
    await upload(client, "changed-content", "report", "report.txt", b"one")
    response = await upload(client, "changed-content", "report", "report.txt", b"two longer")
    assert response.status_code == 201
    assert response.json()["action"] == "EMBED_REQUIRED"
    assert response.json()["version"] == 2
    quota = (await client.get("/v1/tenants/changed-content/quota")).json()
    assert quota["storage_used_bytes"] == 10
    assert [v["version"] for v in quota["versions"]] == [1, 2]
    assert [t["amount_bytes"] for t in quota["transactions"]] == [3, 7]


@pytest.mark.asyncio
async def test_unsupported_extension_returns_415(client):
    await create_tenant(client, "unsupported")
    response = await upload(client, "unsupported", "file", "file.exe", b"binary")
    assert response.status_code == 415
    assert response.json()["error"] == "UNSUPPORTED_FILE_TYPE"


@pytest.mark.asyncio
async def test_smaller_replacement_refunds_only_the_size_delta(client):
    await create_tenant(client, "smaller-replacement")
    await upload(client, "smaller-replacement", "report", "report.txt", b"longer")
    response = await upload(client, "smaller-replacement", "report", "report.txt", b"tiny")
    assert response.status_code == 201
    quota = (await client.get("/v1/tenants/smaller-replacement/quota")).json()
    assert quota["storage_used_bytes"] == 4
    assert quota["transactions"][-1] == {"amount_bytes": -2, "kind": "REFUND"}


@pytest.mark.asyncio
async def test_missing_tenant_and_document_return_404(client):
    signup = await client.post("/v1/auth/signup", json={
        "email": f"missing-{uuid.uuid4().hex}@example.test", "password": "correct horse battery staple",
    })
    client.headers.update({"Authorization": f"Bearer {signup.json()['access_token']}"})
    missing_tenant = await client.get("/v1/tenants/absent/quota")
    assert missing_tenant.status_code == 404
    assert missing_tenant.json()["error"] == "TENANT_NOT_FOUND"
    await create_tenant(client, "missing-document")
    missing_document = await client.delete(
        "/v1/tenants/missing-document/documents/absent"
    )
    assert missing_document.status_code == 404
    assert missing_document.json()["error"] == "DOCUMENT_NOT_FOUND"


@pytest.mark.asyncio
async def test_delete_refunds_exact_active_size_and_records_refund(client):
    await create_tenant(client, "delete-refund", limit=1024**3)
    await upload(client, "delete-refund", "report", "report.txt", b"contents")
    response = await client.delete("/v1/tenants/delete-refund/documents/report")
    assert response.status_code == 200
    assert response.json() == {"deleted": True, "refunded_bytes": 8}
    quota = (await client.get("/v1/tenants/delete-refund/quota")).json()
    assert quota["storage_used_bytes"] == 0
    assert quota["transactions"][-1] == {"amount_bytes": -8, "kind": "REFUND"}


@pytest.mark.asyncio
async def test_reupload_after_soft_delete_advances_version_and_requires_embedding(client):
    await create_tenant(client, "restore-document")
    await upload(client, "restore-document", "report", "report.txt", b"v1")
    await upload(client, "restore-document", "report", "report.txt", b"v2!")
    await client.delete("/v1/tenants/restore-document/documents/report")
    response = await upload(client, "restore-document", "report", "report.txt", b"v1")
    assert response.status_code == 201
    assert response.json()["action"] == "EMBED_REQUIRED"
    assert response.json()["version"] == 3
    quota = (await client.get("/v1/tenants/restore-document/quota")).json()
    assert quota["storage_used_bytes"] == 2
    assert [v["version"] for v in quota["versions"]] == [1, 2, 3]


@pytest.mark.asyncio
async def test_concurrent_double_delete_refunds_once_without_deadlock(client):
    await create_tenant(client, "double-delete")
    await upload(client, "double-delete", "report", "report.txt", b"payload")
    results = await asyncio.wait_for(
        asyncio.gather(
            client.delete("/v1/tenants/double-delete/documents/report"),
            client.delete("/v1/tenants/double-delete/documents/report"),
        ),
        timeout=5,
    )
    assert sorted(result.json()["deleted"] for result in results) == [False, True]
    quota = (await client.get("/v1/tenants/double-delete/quota")).json()
    assert quota["storage_used_bytes"] == 0
    assert [t["kind"] for t in quota["transactions"]] == ["CHARGE", "REFUND"]


@pytest.mark.asyncio
async def test_concurrent_uploads_cannot_overshoot_storage_limit(client):
    await create_tenant(client, "near-limit", limit=10)
    results = await asyncio.wait_for(
        asyncio.gather(
            upload(client, "near-limit", "a", "a.txt", b"123456"),
            upload(client, "near-limit", "b", "b.txt", b"abcdef"),
        ),
        timeout=5,
    )
    assert sorted(result.status_code for result in results) == [201, 413]
    quota = (await client.get("/v1/tenants/near-limit/quota")).json()
    assert quota["storage_used_bytes"] == 6
    assert quota["storage_used_bytes"] <= quota["storage_limit_bytes"]


@pytest.mark.asyncio
async def test_zero_storage_limit_is_valid_but_rejects_positive_uploads(client):
    await create_tenant(client, "zero-limit", limit=0)
    response = await upload(client, "zero-limit", "file", "file.txt", b"x")
    assert response.status_code == 413
    quota = (await client.get("/v1/tenants/zero-limit/quota")).json()
    assert quota["storage_used_bytes"] == 0
    assert quota["storage_limit_bytes"] == 0


@pytest.mark.asyncio
async def test_upload_rejects_content_over_100_mib(client):
    await create_tenant(client, "too-large")
    content = b"x" * (100 * 1024 * 1024 + 1)
    response = await upload(client, "too-large", "large", "large.txt", content)
    assert response.status_code == 413
    assert response.json()["error"] == "UPLOAD_TOO_LARGE"
