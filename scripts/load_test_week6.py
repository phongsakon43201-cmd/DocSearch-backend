from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://docguru:docguru_local@localhost:5432/docguru")
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
VALKEY_URL = os.getenv("VALKEY_URL", "redis://localhost:6379/0")
QUESTION = os.getenv("DOCGURU_LOAD_QUESTION", "load test retrieval")
VECTOR = [1.0, *([0.0] * 1023)]


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


async def run_level(client: httpx.AsyncClient, tenant_id: str, api_key: str, doc_id: str, concurrency: int) -> dict:
    headers = {"X-API-Key": api_key}
    payload = {"tenant_id": tenant_id, "question": QUESTION, "user_roles": [], "limit": 10}

    async def request_one() -> tuple[float, bool]:
        start = time.perf_counter()
        try:
            response = await client.post("/v1/query", json=payload, headers=headers)
            found_document = any(source.get("doc_id") == doc_id for source in response.json().get("sources", [])) if response.status_code < 400 else False
            return (time.perf_counter() - start) * 1000, response.status_code < 400 and found_document
        except httpx.HTTPError:
            return (time.perf_counter() - start) * 1000, False

    outcomes = await asyncio.gather(*(request_one() for _ in range(concurrency)))
    latencies = [latency for latency, _ok in outcomes]
    errors = sum(not ok for _latency, ok in outcomes)
    return {
        "concurrency": concurrency,
        "requests": len(outcomes),
        "p50_ms": round(percentile(latencies, 0.50), 3),
        "p95_ms": round(percentile(latencies, 0.95), 3),
        "p99_ms": round(percentile(latencies, 0.99), 3),
        "p95_over_200ms": percentile(latencies, 0.95) > 200,
        "error_rate": round(errors / len(outcomes), 4),
        "errors": errors,
    }


async def main() -> None:
    import asyncpg
    from qdrant_client import QdrantClient
    from redis.asyncio import Redis

    from docguru_backend.api import create_app
    from docguru_backend.qdrant_store import QdrantStore
    from docguru_backend.rate_limiter import RateLimiter

    pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=10)
    valkey = Redis.from_url(VALKEY_URL, socket_timeout=1.0)
    tenant_id = f"week6-load-{uuid.uuid4().hex}"
    doc_id = "load-document"
    content = b"load test retrieval indexed content"
    try:
        await valkey.ping()
        qdrant_client = QdrantClient(url=QDRANT_URL)
        qdrant_client.get_collections()
        store = QdrantStore(QDRANT_URL, collection="docsearch_prod", dense_size=len(VECTOR), embedder=lambda _text: VECTOR)
        app = create_app(DATABASE_URL, qdrant_store=store, rerank_threshold=0.0, rate_limiter=RateLimiter(valkey, limit=1000))
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://week6-load") as client:
                created_tenant = await client.post("/v1/tenants", json={"tenant_id": tenant_id, "storage_limit_bytes": 1_000_000, "plan_type": "on_premise"})
                if created_tenant.status_code != 201:
                    raise RuntimeError(f"Could not create load-test tenant: HTTP {created_tenant.status_code}")
                created_key = await client.post(f"/v1/tenants/{tenant_id}/api-keys", json={"scopes": ["query"]})
                if created_key.status_code != 201:
                    raise RuntimeError(f"Could not create load-test API key: HTTP {created_key.status_code}")
                api_key = created_key.json()["api_key"]
                store.index_document(
                    tenant_id=tenant_id, doc_id=doc_id, version=1,
                    content_hash=hashlib.sha256(content).hexdigest(), content=content,
                    filename="load.txt", allowed_roles=("public",),
                )
                await client.get("/v1/protected/ping", headers={"X-API-Key": api_key})
                results = [await run_level(client, tenant_id, api_key, doc_id, level) for level in (10, 25, 50)]
            print(json.dumps({"database": "connected", "qdrant": "connected", "valkey": "connected", "results": results}, indent=2))
            store.client.delete(
                collection_name=store.collection,
                points_selector=store.document_filter(tenant_id, doc_id),
                wait=True,
            )
            async with pool.acquire() as connection:
                await connection.execute("DELETE FROM chat_history WHERE tenant_id=$1", tenant_id)
                await connection.execute("DELETE FROM api_keys WHERE tenant_id=$1", tenant_id)
                await connection.execute("DELETE FROM storage_transactions WHERE tenant_id=$1", tenant_id)
                await connection.execute("DELETE FROM document_versions WHERE tenant_id=$1", tenant_id)
                await connection.execute("DELETE FROM documents WHERE tenant_id=$1", tenant_id)
                await connection.execute("DELETE FROM tenant_quotas WHERE tenant_id=$1", tenant_id)
    finally:
        await valkey.aclose()
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
