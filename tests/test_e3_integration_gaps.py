"""Engineer 3 frontend integration contracts against live PostgreSQL 17."""
import os
import uuid

import httpx
import pytest
import pytest_asyncio

from docguru_backend.api import create_app


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN_SECRET", "test-secret-with-sufficient-entropy")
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
                    "TRUNCATE chat_history, project_settings, tenant_members, projects, users, storage_transactions, document_versions, documents, tenant_quotas RESTART IDENTITY CASCADE"
                )
            yield test_client


async def tenant(client, name=None):
    tenant_id = name or f"e3-{uuid.uuid4().hex[:12]}"
    response = await client.post("/v1/tenants", json={
        "tenant_id": tenant_id, "storage_limit_bytes": 100000,
    })
    assert response.status_code == 201, response.text
    return tenant_id


async def signup(client, email=None, tenant_id=None):
    email = email or f"user-{uuid.uuid4().hex[:8]}@example.test"
    payload = {"email": email, "password": "Correct Horse Battery Staple 42!"}
    if tenant_id:
        payload["tenant_id"] = tenant_id
    response = await client.post("/v1/auth/signup", json=payload)
    assert response.status_code == 201, response.text
    return email, response.json()["access_token"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


async def upload(client, tenant_id, file_id, roles=None):
    headers = client.headers.get("Authorization")
    if not headers:
        _email, token = await signup(client, tenant_id=tenant_id)
        client.headers.update(auth(token))
    return await client.post(
        f"/v1/tenants/{tenant_id}/documents",
        data={"file_id": file_id, **({"allowed_roles": roles} if roles else {})},
        files={"file": (f"{file_id}.txt", b"hello", "text/plain")},
    )


@pytest.mark.asyncio
async def test_document_library_returns_active_rows_quota_and_upload_roles(client):
    tenant_id = await tenant(client)
    _, token = await signup(client, tenant_id=tenant_id)
    client.headers.update(auth(token))
    uploaded = await upload(client, tenant_id, "handbook", ["manager", "employee"])
    assert uploaded.status_code == 201
    response = await client.get(f"/v1/tenants/{tenant_id}/documents?limit=10&offset=0", headers=auth(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["storage_used_bytes"] == 5
    assert body["storage_limit_bytes"] == 100000
    assert body["documents"][0]["allowed_roles"] == ["manager", "employee"]
    assert body["documents"][0]["file_version"] == 1
    await client.delete(f"/v1/tenants/{tenant_id}/documents/handbook", headers=auth(token))
    assert (await client.get(f"/v1/tenants/{tenant_id}/documents", headers=auth(token))).json()["documents"] == []


@pytest.mark.asyncio
async def test_same_content_role_change_updates_search_access_payload(client):
    tenant_id = await tenant(client)
    class RoleRecordingStore:
        roles = None
        def is_unchanged(self, *_args):
            return True
        def index_document(self, **kwargs):
            self.roles = kwargs["allowed_roles"]
        def update_document_roles(self, _tenant_id, _file_id, roles):
            self.roles = roles
    store = RoleRecordingStore()
    client._transport.app.state.storage._qdrant_store = store
    assert (await upload(client, tenant_id, "policy", ["employee"])).status_code == 201
    repeated = await upload(client, tenant_id, "policy", ["manager"])
    assert repeated.status_code == 200
    assert store.roles == ["manager"]


@pytest.mark.asyncio
async def test_signup_login_me_and_signed_token_rejection(client):
    email, token = await signup(client)
    login = await client.post("/v1/auth/login", json={
        "email": email, "password": "Correct Horse Battery Staple 42!",
    })
    assert login.status_code == 200
    assert (await client.get("/v1/auth/me", headers=auth(token))).json()["email"] == email
    body, signature = token.split(".", 1)
    bad = body + "." + ("A" if signature[0] != "A" else "B") + signature[1:]
    assert (await client.get("/v1/auth/me", headers=auth(bad))).status_code == 401
    assert (await client.post("/v1/auth/login", json={
        "email": email, "password": "wrong",
    })).status_code == 401


@pytest.mark.asyncio
async def test_projects_shared_visibility_and_admin_member_management(client):
    tenant_id = await tenant(client)
    owner_email, owner_token = await signup(client, tenant_id=tenant_id)
    member_email, member_token = await signup(client)
    created = await client.post(f"/v1/tenants/{tenant_id}/projects", headers=auth(owner_token), json={
        "name": "Private project", "visibility": "shared",
    })
    assert created.status_code == 201, created.text
    project_id = created.json()["project_id"]
    assert any(p["project_id"] == project_id for p in (await client.get(
        f"/v1/tenants/{tenant_id}/projects", headers=auth(owner_token)
    )).json()["projects"])
    invite = await client.post(f"/v1/tenants/{tenant_id}/members", headers=auth(owner_token), json={
        "email": member_email, "role": "employee",
    })
    assert invite.status_code == 201, invite.text
    shared = await client.get(f"/v1/tenants/{tenant_id}/projects", headers=auth(member_token))
    assert any(p["project_id"] == project_id for p in shared.json()["projects"])
    assert (await client.patch(f"/v1/tenants/{tenant_id}/members/{member_email}",
        headers=auth(owner_token), json={"role": "admin"})).status_code == 200
    assert (await client.get(f"/v1/tenants/{tenant_id}/members", headers=auth(owner_token))).json()["members"]
    assert (await client.patch(f"/v1/tenants/{tenant_id}/projects/{project_id}", headers=auth(owner_token),
        json={"name": "Renamed", "description": "", "visibility": "shared"})).status_code == 200
    assert (await client.delete(f"/v1/tenants/{tenant_id}/members/{member_email}",
        headers=auth(owner_token))).status_code == 204
    assert (await client.delete(f"/v1/tenants/{tenant_id}/projects/{project_id}",
        headers=auth(owner_token))).status_code == 204


@pytest.mark.asyncio
async def test_chat_log_pagination_feedback_and_project_scoped_delete(client):
    tenant_id = await tenant(client)
    _, token = await signup(client, tenant_id=tenant_id)
    async with client._transport.app.state.pool.acquire() as conn:
        project = await conn.fetchval("INSERT INTO projects(tenant_id,owner_user_id,name) SELECT $1,user_id,'Chat project' FROM users WHERE lower(email)=(SELECT lower(email) FROM tenant_members WHERE tenant_id=$1 AND role='owner') RETURNING project_id", tenant_id)
        await conn.execute("INSERT INTO chat_history (tenant_id,question,answer,project_id) VALUES ($1,'q1','a1',$2),($1,'q2','a2',NULL)", tenant_id, str(project))
        row_id = await conn.fetchval("SELECT id FROM chat_history WHERE tenant_id=$1 ORDER BY id LIMIT 1", tenant_id)
    listing = await client.get(f"/v1/tenants/{tenant_id}/chat-logs?limit=1", headers=auth(token))
    assert listing.status_code == 200 and len(listing.json()["chat_logs"]) == 1
    dislike = await client.patch(f"/v1/tenants/{tenant_id}/chat-logs/{row_id}/dislike",
        headers=auth(token), json={"dislike": True})
    assert dislike.status_code == 200 and dislike.json()["dislike"] is True
    toggled = await client.patch(f"/v1/tenants/{tenant_id}/chat-logs/{row_id}/dislike",
        headers=auth(token))
    assert toggled.status_code == 200 and toggled.json()["dislike"] is False
    deleted = await client.delete(f"/v1/tenants/{tenant_id}/chat-logs?project_id={project}", headers=auth(token))
    assert deleted.status_code == 200 and deleted.json()["deleted_count"] == 1
    assert (await client.get(f"/v1/tenants/{tenant_id}/chat-logs", headers=auth(token))).json()["total"] == 1
    deleted = await client.delete(f"/v1/tenants/{tenant_id}/chat-logs", headers=auth(token))
    assert deleted.json()["deleted_count"] == 1


@pytest.mark.asyncio
async def test_project_settings_query_defaults_and_cors_preflight(client):
    tenant_id = await tenant(client)
    _, token = await signup(client, tenant_id=tenant_id)
    created = await client.post(f"/v1/tenants/{tenant_id}/projects", headers=auth(token), json={
        "name": "Research", "visibility": "private",
    })
    assert created.status_code == 201, created.text
    project_id = created.json()["project_id"]
    settings = {"system_prompt": "Be concise", "answer_language": "th", "top_k": 7,
        "threshold": 0.42, "memory_enabled": True, "memory_turns": 4}
    saved = await client.patch(
        f"/v1/tenants/{tenant_id}/projects/{project_id}/settings",
        headers=auth(token), json=settings,
    )
    assert saved.status_code == 200 and saved.json()["top_k"] == 7
    assert (await client.get(f"/v1/tenants/{tenant_id}/projects/{project_id}/settings",
        headers=auth(token))).json()["system_prompt"] == "Be concise"
    captured = {}
    async def query_stub(**kwargs):
        captured.update(kwargs)
        return {"answer": "ok"}
    client._transport.app.state.query.query = query_stub
    query_response = await client.post("/v1/query", headers=auth(token), json={
        "tenant_id": tenant_id, "question": "hello", "project_id": project_id,
    })
    assert query_response.status_code == 200
    assert captured["limit"] == 7 and captured["threshold"] == 0.42
    assert captured["project_id"] == project_id and captured["system_prompt"] == "Be concise"
    preflight = await client.options("/v1/auth/me", headers={
        "Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET",
    })
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "http://localhost:3000"
