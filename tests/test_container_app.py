from __future__ import annotations

import httpx
import pytest

from docguru_backend.app import create_production_app
from docguru_ai.adapters import E1DocumentIngestionAdapter


class HealthyPool:
    async def fetchval(self, query: str):
        assert query == "SELECT 1"
        return 1


class HealthyQdrantClient:
    def collection_exists(self, collection: str) -> bool:
        assert collection == "docsearch_prod"
        return True


class HealthyValkey:
    async def ping(self):
        return True


@pytest.fixture
def app(monkeypatch):
    config = {
        "DATABASE_URL": "postgresql://user:password@localhost/db",
        "QDRANT_URL": "http://localhost:6333",
        "QDRANT_API_KEY": "qdrant-test-key",
        "QDRANT_COLLECTION": "docsearch_prod",
        "VALKEY_URL": "redis://localhost:6379/0",
        "CORS_ALLOW_ORIGINS": "https://app.example.test",
        "AUTH_TOKEN_SECRET": "a-test-secret-with-at-least-32-characters",
    }
    for name, value in config.items():
        monkeypatch.setenv(name, value)
    return create_production_app()


async def request(app, path: str):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


@pytest.mark.asyncio
async def test_healthz_reports_liveness_without_dependency_checks(app):
    response = await request(app, "/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_readyz_reports_all_dependencies_healthy(app):
    app.state.pool = HealthyPool()
    app.state.qdrant_store.client = HealthyQdrantClient()
    app.state.owned_valkey = HealthyValkey()

    response = await request(app, "/readyz")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "dependencies": {"postgres": "ok", "qdrant": "ok", "valkey": "ok"},
    }


@pytest.mark.asyncio
async def test_readyz_reports_degraded_dependencies_with_503(app):
    class UnavailablePool:
        async def fetchval(self, _query: str):
            raise OSError("database unavailable")

    app.state.pool = UnavailablePool()
    app.state.qdrant_store.client = HealthyQdrantClient()
    app.state.owned_valkey = HealthyValkey()

    response = await request(app, "/readyz")

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "dependencies": {"postgres": "error", "qdrant": "ok", "valkey": "ok"},
    }


def test_production_app_reads_deployment_environment(app):
    assert app.state.qdrant_store.collection == "docsearch_prod"
    assert app.state.qdrant_store.pretokenize("พนักงานลาพักร้อน")
    assert isinstance(app.state.qdrant_store.ingestion_adapter, E1DocumentIngestionAdapter)
    cors = next(middleware for middleware in app.user_middleware
                if middleware.cls.__name__ == "CORSMiddleware")
    assert cors.kwargs["allow_origins"] == ["https://app.example.test"]
