import os

import httpx
import pytest
from qdrant_client import QdrantClient

from docguru_backend.app import create_production_app


@pytest.mark.asyncio
async def test_production_deterministic_txt_upload_query_delete_lifecycle(monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN_SECRET", "production-deterministic-test-secret")
    monkeypatch.setenv("EMBEDDER_MODE", "deterministic")
    monkeypatch.setenv(
        "DATABASE_URL",
        os.getenv("DATABASE_URL", "postgresql://docguru:docguru_local@localhost:5432/docguru"),
    )
    app = create_production_app()
    qdrant = QdrantClient(":memory:")
    app.state.qdrant_store.client = qdrant

    from docguru_ai import index

    monkeypatch.setattr(index, "_client", qdrant)

    class Reranker:
        threshold = 0.3

        def rank(self, _question, candidates):
            return [{**candidate, "score": 0.9} for candidate in candidates]

        def abstains(self, candidates):
            score = candidates[0]["score"] if candidates else 0.0
            return score < self.threshold, score

    async with app.router.lifespan_context(app):
        app.state.query._reranker = Reranker()
        async with app.state.pool.acquire() as connection:
            await connection.execute(
                "TRUNCATE api_keys, tenant_members, users, storage_transactions, "
                "document_versions, documents, tenant_quotas RESTART IDENTITY CASCADE"
            )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            tenant = await client.post(
                "/v1/tenants", json={"tenant_id": "prod-deterministic", "storage_limit_bytes": 100000}
            )
            assert tenant.status_code == 201, tenant.text
            signup = await client.post("/v1/auth/signup", json={
                "email": "prod-deterministic@example.test",
                "password": "correct horse battery staple",
                "tenant_id": "prod-deterministic",
            })
            assert signup.status_code == 201, signup.text
            headers = {"Authorization": f"Bearer {signup.json()['access_token']}"}
            path = "/v1/tenants/prod-deterministic/documents"
            upload_args = {
                "data": {"file_id": "memo"},
                "files": {"file": ("memo.txt", "Employee leave is 12 days.".encode(), "text/plain")},
                "headers": headers,
            }

            first = await client.post(path, **upload_args)
            assert first.status_code == 201, first.text
            assert first.json()["action"] == "EMBED_REQUIRED"
            repeated = await client.post(path, **upload_args)
            assert repeated.status_code == 200, repeated.text
            assert repeated.json()["action"] == "SKIP_REEMBED"

            query = await client.post("/v1/query", json={
                "tenant_id": "prod-deterministic", "question": "How many leave days?"
            })
            assert query.status_code == 200, query.text
            assert query.json()["sources"][0]["doc_id"] == "memo"

            deleted = await client.delete(f"{path}/memo", headers=headers)
            assert deleted.status_code == 200, deleted.text
            assert deleted.json() == {"deleted": True, "refunded_bytes": len(b"Employee leave is 12 days.")}
            quota = (await client.get("/v1/tenants/prod-deterministic/quota", headers=headers)).json()
            assert quota["storage_used_bytes"] == 0
            assert [transaction["kind"] for transaction in quota["transactions"]] == ["CHARGE", "REFUND"]
