"""Week 6 public contracts against PostgreSQL 17, Qdrant 1.20.3, and Valkey 8."""

from __future__ import annotations

import asyncio
import hashlib
import os

import httpx
import pytest
import pytest_asyncio
from qdrant_client import QdrantClient
from redis.asyncio import Redis

from docguru_backend.api import create_app
from docguru_backend.qdrant_store import QdrantStore
from docguru_backend.rate_limiter import RateLimiter

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://docguru:docguru_local@localhost:5432/docguru")
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
VALKEY_URL = os.getenv("VALKEY_URL", "redis://localhost:6379/0")
COLLECTION = "docsearch_prod"
VECTOR = [1.0, *([0.0] * 1023)]


@pytest_asyncio.fixture
async def live_stack(monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN_SECRET", "week-six-tests-secret-with-enough-entropy")
    valkey = Redis.from_url(VALKEY_URL, decode_responses=True)
    await valkey.ping()
    await valkey.flushdb()
    limiter = RateLimiter(valkey, limit=2, window_seconds=60)
    qdrant = QdrantClient(url=QDRANT_URL)
    if qdrant.collection_exists(COLLECTION):
        qdrant.delete_collection(COLLECTION)
    store = QdrantStore(QDRANT_URL, collection=COLLECTION, dense_size=len(VECTOR), embedder=lambda _text: VECTOR)
    app = create_app(DATABASE_URL, qdrant_store=store, rerank_threshold=0.0, rate_limiter=limiter)
    try:
        async with app.router.lifespan_context(app):
            async with app.state.pool.acquire() as connection:
                await connection.execute("TRUNCATE chat_history, storage_transactions, document_versions, documents, api_keys, tenant_quotas RESTART IDENTITY CASCADE")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                yield app, client, store, valkey
    finally:
        if qdrant.collection_exists(COLLECTION):
            qdrant.delete_collection(COLLECTION)
        await valkey.aclose()


async def tenant(client, tenant_id):
    response = await client.post("/v1/tenants", json={"tenant_id": tenant_id, "storage_limit_bytes": 1000000})
    assert response.status_code == 201, response.text
    signup = await client.post("/v1/auth/signup", json={
        "email": f"{tenant_id}@example.test", "password": "correct horse battery staple",
        "tenant_id": tenant_id,
    })
    assert signup.status_code == 201, signup.text
    tokens = getattr(client, "_tenant_tokens", {})
    tokens[tenant_id] = signup.json()["access_token"]
    client._tenant_tokens = tokens
    client.headers.update({"Authorization": f"Bearer {tokens[tenant_id]}"})


async def api_key(client, tenant_id, scopes=("query",)):
    client.headers.update({"Authorization": f"Bearer {client._tenant_tokens[tenant_id]}"})
    response = await client.post(f"/v1/tenants/{tenant_id}/api-keys", json={"scopes": list(scopes)})
    assert response.status_code == 201, response.text
    return response.json()["api_key"]


@pytest.mark.asyncio
@pytest.mark.parametrize("extension", ["md", "html", "htm"])
async def test_markdown_and_html_upload_dedup_and_immediate_refund(live_stack, extension):
    _app, client, _store, _valkey = live_stack
    await tenant(client, f"extension-{extension}")
    path = f"/v1/tenants/extension-{extension}/documents"
    upload = lambda: client.post(path, data={"file_id": "same"}, files={"file": (f"note.{extension}", b"same bytes")})
    first = await upload()
    repeated = await upload()
    assert first.status_code == 201, first.text
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["action"] == "SKIP_REEMBED"
    quota = (await client.get(f"/v1/tenants/extension-{extension}/quota")).json()
    assert quota["storage_used_bytes"] == 10
    assert len(quota["versions"]) == 1
    assert quota["versions"][0]["content_hash"] == hashlib.sha256(b"same bytes").hexdigest()
    deleted = await client.delete(f"/v1/tenants/extension-{extension}/documents/same")
    assert deleted.status_code == 200 and deleted.json()["refunded_bytes"] == 10
    assert (await client.get(f"/v1/tenants/extension-{extension}/quota")).json()["storage_used_bytes"] == 0


@pytest.mark.asyncio
async def test_mcp_tools_auth_scope_tenant_and_query_rbac(live_stack):
    _app, client, store, _valkey = live_stack
    await tenant(client, "mcp-a")
    await tenant(client, "mcp-b")
    key = await api_key(client, "mcp-a")
    admin_key = await api_key(client, "mcp-a", ("admin",))
    store.index_document(tenant_id="mcp-a", doc_id="public", version=1, content_hash="p", content=b"public knowledge", filename="p.txt", allowed_roles=("public",))
    store.index_document(tenant_id="mcp-a", doc_id="private", version=1, content_hash="s", content=b"private knowledge", filename="s.txt", allowed_roles=("finance",))
    headers = {"X-API-Key": key}
    listed = await client.get("/mcp/tools?tenant_id=mcp-a", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["tools"][0]["name"] == "search_knowledge_base"
    assert (await client.get("/mcp/tools?tenant_id=mcp-a", headers={"X-API-Key": "invalid"})).status_code == 401
    assert (await client.get("/mcp/tools?tenant_id=mcp-a")).status_code == 401
    assert (await client.get("/mcp/tools?tenant_id=mcp-a", headers={"X-API-Key": admin_key})).status_code == 403
    mismatch = await client.post("/mcp/tools/call", headers=headers, json={"name": "search_knowledge_base", "arguments": {"tenant_id": "mcp-b", "question": "knowledge"}})
    assert mismatch.status_code == 403
    await _valkey.flushdb()
    call = await client.post("/mcp/tools/call", headers=headers, json={"name": "search_knowledge_base", "arguments": {"tenant_id": "mcp-a", "question": "knowledge", "user_roles": ["finance"]}})
    assert call.status_code == 200, call.text
    assert {row["doc_id"] for row in call.json()["structuredContent"]["sources"]} == {"public"}
    await _valkey.flushdb()
    rpc = await client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"tenant_id": "mcp-a"}})
    assert rpc.status_code == 200 and rpc.json()["result"]["tools"][0]["name"] == "search_knowledge_base"
    await _valkey.flushdb()
    rpc_call = await client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "search_knowledge_base", "arguments": {"tenant_id": "mcp-a", "question": "knowledge"}}})
    assert rpc_call.status_code == 200 and rpc_call.json()["id"] == 2
    assert rpc_call.json()["result"]["isError"] is False
    assert {row["doc_id"] for row in rpc_call.json()["result"]["structuredContent"]["sources"]} == {"public"}
    mismatch_rpc = await client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"tenant_id": "mcp-a", "name": "search_knowledge_base", "arguments": {"tenant_id": "mcp-b", "question": "knowledge"}}})
    assert mismatch_rpc.status_code == 403
    await _valkey.flushdb()
    unknown_rpc = await client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 4, "method": "tools/unknown", "params": {"tenant_id": "mcp-a"}})
    assert unknown_rpc.status_code == 200
    assert unknown_rpc.json()["error"]["code"] == -32601
    assert unknown_rpc.json()["id"] == 4
    await _valkey.flushdb()
    unknown_without_tenant = await client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 5, "method": "tools/unknown"})
    assert unknown_without_tenant.status_code == 200
    assert unknown_without_tenant.json()["error"]["code"] == -32601


@pytest.mark.asyncio
async def test_rate_limit_headers_429_and_query_api_key(live_stack):
    _app, client, _store, valkey = live_stack
    await tenant(client, "limited")
    key = await api_key(client, "limited")
    payload = {"tenant_id": "limited", "question": "nothing", "user_roles": []}
    responses = [await client.post("/v1/query", json=payload, headers={"X-API-Key": key}) for _ in range(3)]
    assert [response.status_code for response in responses] == [200, 200, 429]
    headers = responses[-1].headers
    assert headers["x-ratelimit-limit"] == "2"
    assert headers["x-ratelimit-remaining"] == "0"
    assert int(headers["x-ratelimit-reset"]) > 0
    assert int(headers["retry-after"]) > 0


@pytest.mark.asyncio
async def test_valkey_sliding_window_is_atomic_for_concurrent_requests(live_stack):
    _app, client, _store, _valkey = live_stack
    await tenant(client, "atomic-limit")
    secret = await api_key(client, "atomic-limit")
    responses = await asyncio.gather(*(
        client.get("/mcp/tools?tenant_id=atomic-limit", headers={"X-API-Key": secret})
        for _ in range(10)
    ))
    assert [response.status_code for response in responses].count(200) == 2
    limited = [response for response in responses if response.status_code == 429]
    assert len(limited) == 8
    assert all(response.headers["x-ratelimit-limit"] == "2" for response in limited)
    assert all(response.headers["x-ratelimit-remaining"] == "0" for response in limited)
    assert all(int(response.headers["retry-after"]) > 0 for response in limited)


@pytest.mark.asyncio
async def test_revoked_key_is_rejected_by_mcp(live_stack):
    _app, client, _store, _valkey = live_stack
    await tenant(client, "mcp-revoked")
    created = await client.post("/v1/tenants/mcp-revoked/api-keys", json={"scopes": ["query"]})
    secret = created.json()["api_key"]
    key_id = created.json()["key_id"]
    assert (await client.post(f"/v1/tenants/mcp-revoked/api-keys/{key_id}/revoke")).status_code == 200
    response = await client.get("/mcp/tools?tenant_id=mcp-revoked", headers={"X-API-Key": secret})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_api_key_last_used_is_refreshed_at_most_once_per_minute(live_stack):
    app, client, _store, _valkey = live_stack
    await tenant(client, "key-last-used")
    secret = await api_key(client, "key-last-used")
    async with app.state.pool.acquire() as connection:
        await connection.execute("UPDATE api_keys SET last_used_at=now()-interval '2 minutes'")
    headers = {"X-API-Key": secret}
    assert (await client.get("/v1/protected/ping", headers=headers)).status_code == 200
    async with app.state.pool.acquire() as connection:
        first = await connection.fetchval("SELECT last_used_at FROM api_keys")
    assert (await client.get("/v1/protected/ping", headers=headers)).status_code == 200
    async with app.state.pool.acquire() as connection:
        second = await connection.fetchval("SELECT last_used_at FROM api_keys")
    assert second == first


@pytest.mark.asyncio
async def test_unlimited_cloud_query_still_updates_usage_meter(live_stack):
    app, client, _store, _valkey = live_stack
    await tenant(client, "cloud-unlimited-meter")
    response = await client.post("/v1/query", json={"tenant_id": "cloud-unlimited-meter", "question": "meter usage"})
    assert response.status_code == 200, response.text
    async with app.state.pool.acquire() as connection:
        used = await connection.fetchval("SELECT queries_used_month FROM tenant_quotas WHERE tenant_id='cloud-unlimited-meter'")
    assert used == 1


@pytest.mark.asyncio
async def test_plan_change_during_retrieval_does_not_skip_cloud_metering(live_stack, monkeypatch):
    app, client, store, _valkey = live_stack
    await client.post("/v1/tenants", json={"tenant_id": "plan-switch", "storage_limit_bytes": 1_000_000, "plan_type": "on_premise"})
    loop = asyncio.get_running_loop()
    original = store.hybrid_query_rrf

    async def switch_plan():
        async with app.state.pool.acquire() as connection:
            await connection.execute("UPDATE tenant_quotas SET plan_type='cloud', query_limit_monthly=5 WHERE tenant_id='plan-switch'")

    def retrieval_with_plan_switch(**kwargs):
        asyncio.run_coroutine_threadsafe(switch_plan(), loop).result(timeout=5)
        return original(**kwargs)

    monkeypatch.setattr(store, "hybrid_query_rrf", retrieval_with_plan_switch)
    response = await client.post("/v1/query", json={"tenant_id": "plan-switch", "question": "plan transition"})
    assert response.status_code == 200, response.text
    async with app.state.pool.acquire() as connection:
        used = await connection.fetchval("SELECT queries_used_month FROM tenant_quotas WHERE tenant_id='plan-switch'")
    assert used == 1


@pytest.mark.asyncio
async def test_valkey_failure_uses_memory_fallback_without_bypassing_mcp_auth(live_stack):
    _app, client, _store, valkey = live_stack
    await tenant(client, "fallback")
    key = await api_key(client, "fallback")
    from redis.asyncio import Redis
    _app.state.rate_limiter = RateLimiter(Redis.from_url("redis://127.0.0.1:1", socket_connect_timeout=0.1, socket_timeout=0.1), limit=2, window_seconds=60)
    response = await client.get("/mcp/tools?tenant_id=fallback", headers={"X-API-Key": key})
    assert response.status_code == 200, response.text
    assert response.headers["x-ratelimit-backend"] == "memory-fallback"
    denied = await client.get("/mcp/tools?tenant_id=fallback", headers={"X-API-Key": "invalid"})
    assert denied.status_code == 401


def test_reference_clients_expose_minimal_request_helpers():
    from clients.voicebot_client import VoicebotClient
    from clients.event_stream_client import EventStreamClient
    from clients.pitchsmith_client import PitchSmithClient
    assert VoicebotClient("http://localhost", "key").tool_call_payload("tenant", "question")
    assert EventStreamClient("http://localhost", "key").json_rpc_payload("tenant", "question")
    assert PitchSmithClient("http://localhost", "key").tools_url("tenant").endswith("tenant_id=tenant")


@pytest.mark.asyncio
async def test_reference_clients_smoke_against_mcp(live_stack):
    _app, client, _store, _valkey = live_stack
    from clients.voicebot_client import VoicebotClient
    from clients.event_stream_client import EventStreamClient
    from clients.pitchsmith_client import PitchSmithClient

    await tenant(client, "client-smoke")
    voice_key = await api_key(client, "client-smoke")
    event_key = await api_key(client, "client-smoke")
    pitch_key = await api_key(client, "client-smoke")
    base_url = str(client.base_url)
    voicebot = VoicebotClient(base_url, voice_key, client=client)
    event_stream = EventStreamClient(base_url, event_key, client=client)
    pitchsmith = PitchSmithClient(base_url, pitch_key, client=client)
    assert "structuredContent" in await voicebot.search("client-smoke", "voice query")
    assert "result" in await event_stream.search("client-smoke", "event query")
    assert "search_knowledge_base" in str(await pitchsmith.tools("client-smoke"))
