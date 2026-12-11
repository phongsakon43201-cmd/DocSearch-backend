"""Week 5 public HTTP contracts, backed by the live PostgreSQL test database."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os

import httpx
import pytest
import pytest_asyncio

from docguru_backend.api import create_app
from docguru_backend.line_webhook_service import (
    HttpxLineContentFetcher,
    LineContentFetcher,
    ReceiptInspectorAdapter,
    StubReceiptInspectorAdapter,
)

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://docguru:docguru_local@localhost:5432/docguru"
)
CHANNEL_SECRET = "week5-test-channel-secret"


class FakeContentFetcher:
    def __init__(self, content: bytes = b"receipt image bytes", error: Exception | None = None):
        self.content = content
        self.error = error
        self.calls: list[str] = []

    async def fetch(self, message_id: str) -> bytes:
        self.calls.append(message_id)
        if self.error:
            raise self.error
        return self.content


class FakeReceiptInspector:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.calls: list[dict] = []

    async def inspect(
        self, *, tenant_id: str, message_id: str, media_type: str,
        content: bytes, content_hash: str, submitted_by: str | None = None,
    ) -> dict:
        self.calls.append({
            "tenant_id": tenant_id, "message_id": message_id,
            "media_type": media_type, "content": content,
            "content_hash": content_hash,
            "submitted_by": submitted_by,
        })
        if self.error:
            raise self.error
        return {"accepted": True, "content_hash": content_hash}


@pytest_asyncio.fixture
async def live_app(monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_SECRET", CHANNEL_SECRET)
    monkeypatch.setenv("AUTH_TOKEN_SECRET", "week-five-tests-secret-with-enough-entropy")
    fetcher = FakeContentFetcher()
    inspector = FakeReceiptInspector()
    app = create_app(DATABASE_URL, line_content_fetcher=fetcher,
                     receipt_inspector=inspector)
    async with app.router.lifespan_context(app):
        async with app.state.pool.acquire() as connection:
            await connection.execute(
                "TRUNCATE line_webhook_jobs, line_channels, api_keys, chat_history, "
                "storage_transactions, document_versions, documents, tenant_quotas "
                "RESTART IDENTITY CASCADE"
            )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield app, client, fetcher, inspector


async def create_tenant(client, tenant_id: str) -> None:
    response = await client.post("/v1/tenants", json={
        "tenant_id": tenant_id, "storage_limit_bytes": 1_000_000,
    })
    assert response.status_code == 201, response.text
    signup = await client.post("/v1/auth/signup", json={
        "email": f"{tenant_id}@example.test", "password": "correct horse battery staple",
        "tenant_id": tenant_id,
    })
    assert signup.status_code == 201, signup.text
    client.headers.update({"Authorization": f"Bearer {signup.json()['access_token']}"})


@pytest.mark.asyncio
async def test_api_key_create_reveal_masked_list_and_scoped_use(live_app):
    app, client, _fetcher, _inspector = live_app
    await create_tenant(client, "keys-a")
    created = await client.post("/v1/tenants/keys-a/api-keys", json={"scopes": ["query"]})
    assert created.status_code == 201, created.text
    secret = created.json()["api_key"]
    assert secret.startswith("dg_live_")
    key_id = created.json()["key_id"]

    listing = await client.get("/v1/tenants/keys-a/api-keys")
    assert listing.status_code == 200
    assert listing.json()[0]["key_prefix"].startswith("dg_live_")
    assert secret not in listing.text
    assert "key_hash" not in listing.text
    async with app.state.pool.acquire() as connection:
        row = await connection.fetchrow(
            "SELECT key_hash, key_prefix FROM api_keys WHERE key_id=$1", key_id
        )
    assert row["key_hash"] == hashlib.sha256(secret.encode()).hexdigest()
    assert secret not in row["key_prefix"]

    allowed = await client.get("/v1/protected/ping", headers={"X-API-Key": secret})
    assert allowed.status_code == 200
    async with app.state.pool.acquire() as connection:
        used_at = await connection.fetchval(
            "SELECT last_used_at FROM api_keys WHERE key_id=$1", key_id
        )
    assert used_at is not None
    denied_scope = await client.get("/v1/protected/admin", headers={"X-API-Key": secret})
    assert denied_scope.status_code == 403


@pytest.mark.asyncio
async def test_api_key_missing_invalid_revoked_and_delete(live_app):
    _app, client, _fetcher, _inspector = live_app
    await create_tenant(client, "keys-b")
    assert (await client.get("/v1/protected/ping")).status_code == 401
    assert (await client.get("/v1/protected/ping", headers={"X-API-Key": "wrong"})).status_code == 401

    created = await client.post("/v1/tenants/keys-b/api-keys", json={"scopes": ["query"]})
    key_id, secret = created.json()["key_id"], created.json()["api_key"]
    revoked = await client.post(f"/v1/tenants/keys-b/api-keys/{key_id}/revoke")
    assert revoked.status_code == 200
    assert (await client.get("/v1/protected/ping", headers={"X-API-Key": secret})).status_code == 401
    listing = await client.get("/v1/tenants/keys-b/api-keys")
    assert listing.json()[0]["revoked_at"] is not None
    deleted = await client.delete(f"/v1/tenants/keys-b/api-keys/{key_id}")
    assert deleted.status_code == 204
    assert (await client.get("/v1/tenants/keys-b/api-keys")).json() == []


def signed_body(body: bytes) -> str:
    digest = hmac.new(CHANNEL_SECRET.encode(), body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def line_body(event_id: str, message_id: str, user_id: str | None = None) -> bytes:
    return json.dumps({
        "destination": "U-destination-1",
        "events": [{
            "type": "message", "webhookEventId": event_id,
            "source": {"userId": user_id} if user_id else {},
            "message": {"id": message_id, "type": "image"},
        }],
    }, separators=(",", ":")).encode()


async def register_line_channel(app, tenant_id="line-a") -> None:
    await create_tenant_from_pool(app, tenant_id)
    async with app.state.pool.acquire() as connection:
        await connection.execute(
            "INSERT INTO line_channels (destination_id, tenant_id) VALUES ($1,$2)",
            "U-destination-1", tenant_id,
        )


async def create_tenant_from_pool(app, tenant_id: str) -> None:
    async with app.state.pool.acquire() as connection:
        await connection.execute(
            "INSERT INTO tenant_quotas (tenant_id, storage_limit_bytes) VALUES ($1,1000000)",
            tenant_id,
        )


@pytest.mark.asyncio
async def test_line_rejects_missing_invalid_signature_or_unset_secret(live_app, monkeypatch):
    _app, client, _fetcher, _inspector = live_app
    body = line_body("evt-auth", "msg-auth")
    missing = await client.post("/webhooks/line", content=body)
    invalid = await client.post("/webhooks/line", content=body,
                                headers={"X-Line-Signature": "invalid"})
    monkeypatch.delenv("LINE_CHANNEL_SECRET")
    unset = await client.post("/webhooks/line", content=body,
                              headers={"X-Line-Signature": signed_body(body)})
    assert [missing.status_code, invalid.status_code, unset.status_code] == [401, 401, 401]


@pytest.mark.asyncio
async def test_line_valid_signature_acknowledges_queues_and_processes_media(live_app):
    app, client, fetcher, inspector = live_app
    await register_line_channel(app)
    body = line_body("evt-success", "msg-success", "line-user-123")
    response = await client.post("/webhooks/line", content=body,
                                 headers={"X-Line-Signature": signed_body(body)})
    assert response.status_code == 200, response.text
    job_id = response.json()["jobs"][0]["job_id"]
    status = await client.get(f"/v1/tenants/line-a/line-jobs/{job_id}")
    assert status.status_code == 200
    assert status.json()["status"] == "COMPLETED"
    expected_hash = hashlib.sha256(b"receipt image bytes").hexdigest()
    assert fetcher.calls == ["msg-success"]
    assert inspector.calls == [{
        "tenant_id": "line-a", "message_id": "msg-success", "media_type": "image",
        "content": b"receipt image bytes", "content_hash": expected_hash,
        "submitted_by": "line-user-123",
    }]
    assert status.json()["result_json"]["content_hash"] == expected_hash


@pytest.mark.asyncio
async def test_line_duplicate_event_or_message_is_not_processed_twice(live_app):
    app, client, fetcher, inspector = live_app
    await register_line_channel(app)
    first_body = line_body("evt-duplicate", "msg-duplicate")
    second_body = line_body("evt-duplicate", "msg-other")
    third_body = line_body("evt-other", "msg-duplicate")
    for body in (first_body, second_body, third_body):
        response = await client.post("/webhooks/line", content=body,
                                     headers={"X-Line-Signature": signed_body(body)})
        assert response.status_code == 200
    async with app.state.pool.acquire() as connection:
        count = await connection.fetchval(
            "SELECT count(*) FROM line_webhook_jobs WHERE tenant_id='line-a'"
        )
    assert count == 1
    assert fetcher.calls == ["msg-duplicate"]
    assert len(inspector.calls) == 1


@pytest.mark.asyncio
async def test_line_duplicate_identifiers_are_isolated_by_tenant(live_app):
    app, client, fetcher, _inspector = live_app
    await register_line_channel(app, "line-one")
    await create_tenant_from_pool(app, "line-two")
    async with app.state.pool.acquire() as connection:
        await connection.execute(
            "INSERT INTO line_channels (destination_id, tenant_id) VALUES ($1,$2)",
            "U-destination-2", "line-two",
        )
    for destination, tenant_id in (("U-destination-1", "line-one"),
                                   ("U-destination-2", "line-two")):
        body = json.dumps({
            "destination": destination,
            "events": [{"type": "message", "webhookEventId": "same-event",
                        "message": {"id": "same-message", "type": "image"}}],
        }, separators=(",", ":")).encode()
        response = await client.post("/webhooks/line", content=body,
                                     headers={"X-Line-Signature": signed_body(body)})
        job_id = response.json()["jobs"][0]["job_id"]
        job = await client.get(f"/v1/tenants/{tenant_id}/line-jobs/{job_id}")
        assert response.status_code == 200
        assert job.status_code == 200
    assert fetcher.calls == ["same-message", "same-message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["fetch", "inspect"])
async def test_line_records_failed_media_jobs(live_app, failure):
    app, client, fetcher, inspector = live_app
    await register_line_channel(app, f"line-{failure}")
    if failure == "fetch":
        fetcher.error = RuntimeError("content unavailable")
    else:
        inspector.error = RuntimeError("inspection unavailable")
    body = line_body(f"evt-{failure}", f"msg-{failure}")
    response = await client.post("/webhooks/line", content=body,
                                 headers={"X-Line-Signature": signed_body(body)})
    job_id = response.json()["jobs"][0]["job_id"]
    status = await client.get(f"/v1/tenants/line-{failure}/line-jobs/{job_id}")
    assert response.status_code == 200
    assert status.json()["status"] == "FAILED"
    assert failure in status.json()["error_message"] or "unavailable" in status.json()["error_message"]


def test_receipt_inspector_protocol_is_runtime_checkable():
    assert isinstance(StubReceiptInspectorAdapter(), ReceiptInspectorAdapter)
    assert isinstance(FakeReceiptInspector(), ReceiptInspectorAdapter)
    assert isinstance(FakeContentFetcher(), LineContentFetcher)
    assert isinstance(HttpxLineContentFetcher(access_token="test"), LineContentFetcher)
