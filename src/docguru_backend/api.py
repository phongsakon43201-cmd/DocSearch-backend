from __future__ import annotations

import asyncio
import base64
import csv
import hmac
import io
import json
import os
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import date

import asyncpg
from fastapi import (
    BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException,
    Query, Request, UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field

from docguru_backend.local_env import load_local_env

load_local_env(Path(__file__).resolve().parents[2] / ".env")

from docguru_backend.qdrant_store import QdrantStore
from docguru_backend.auth_service import (
    AuthTokenSecretUnavailable,
    auth_token_secret,
    hash_password,
    issue_token,
    verify_password,
    verify_token,
)

from docguru_backend.storage_service import (
    DocumentNotFound,
    InvalidTenant,
    MAX_UPLOAD_BYTES,
    QuotaExceeded,
    StorageService,
    TenantNotFound,
    migration_sql,
)
from docguru_backend.query_service import (
    EmbedderUnavailable,
    AnswerGeneratorAdapter,
    QueryQuotaExceeded,
    QueryService,
    QueryTenantNotFound,
)
from docguru_backend.rerank_client import RerankClient, RerankerAdapter
from docguru_backend.duckdb_router import TabularQueryAdapter
from docguru_backend.api_key_service import ApiKeyNotFound, ApiKeyService, InvalidApiKeyScopes
from docguru_backend.line_webhook_service import (
    HttpxLineContentFetcher, LineContentFetcher, LineWebhookService,
    ReceiptInspectorAdapter, StubReceiptInspectorAdapter,
)
from docguru_backend.rate_limiter import RateLimiter
from docguru_backend.mcp_server import call_tool as call_mcp_tool, list_tools as list_mcp_tools
from redis.asyncio import Redis


class TenantRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=200)
    storage_limit_bytes: int = Field(ge=0)
    plan_type: str = Field(default="cloud", pattern="^(cloud|on_premise)$")
    query_limit_monthly: int | None = Field(default=None, ge=0)


class QueryRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=200)
    question: str = Field(min_length=1)
    user_id: str | None = None
    session_id: str | None = None
    user_roles: list[str] = Field(default_factory=list)
    file_path_prefix: str | None = None
    limit: int | None = Field(default=None, ge=1, le=100)
    project_id: str | None = None
    system_prompt: str | None = None
    answer_language: str | None = None
    threshold: float | None = Field(default=None, ge=0, le=1)
    memory_enabled: bool | None = None
    memory_turns: int | None = Field(default=None, ge=0)


class SignupRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=1024)
    tenant_id: str | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


class ProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    visibility: str = Field(default="private", pattern="^(private|shared)$")


class ProjectPatchRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    visibility: str | None = Field(default=None, pattern="^(private|shared)$")


class MemberRequest(BaseModel):
    email: str
    role: str = Field(pattern="^(admin|manager|employee|viewer)$")


class MemberPatchRequest(BaseModel):
    role: str = Field(pattern="^(admin|manager|employee|viewer)$")


class ProjectSettingsRequest(BaseModel):
    system_prompt: str | None = None
    answer_language: str | None = None
    top_k: int | None = Field(default=None, ge=1, le=100)
    threshold: float | None = Field(default=None, ge=0, le=1)
    memory_enabled: bool | None = None
    memory_turns: int | None = Field(default=None, ge=0)


class DislikeRequest(BaseModel):
    dislike: bool | None = None


class ApiKeyRequest(BaseModel):
    scopes: list[str] = Field(default_factory=lambda: ["query"], min_length=1)


def create_app(
    database_url: str,
    qdrant_store: QdrantStore | None = None,
    *,
    rerank_threshold: float = 0.30,
    line_content_fetcher: LineContentFetcher | None = None,
    receipt_inspector: ReceiptInspectorAdapter | None = None,
    reranker: RerankerAdapter | None = None,
    duckdb_router: TabularQueryAdapter | None = None,
    answer_generator: AnswerGeneratorAdapter | None = None,
    rate_limiter: RateLimiter | None = None,
    close_qdrant_client: bool = False,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.owned_valkey = None
        pool = await asyncpg.create_pool(database_url, min_size=1, max_size=10)
        try:
            if os.getenv("DOCGURU_SKIP_STARTUP_MIGRATIONS") != "1":
                async with pool.acquire() as connection:
                    await connection.execute(migration_sql())
            app.state.pool = pool
            if qdrant_store is not None:
                await asyncio.to_thread(qdrant_store.initialize)
            app.state.qdrant_store = qdrant_store
            app.state.storage = StorageService(pool, qdrant_store=qdrant_store)
            app.state.query = QueryService(
                pool,
                qdrant_store,
                reranker=reranker or RerankClient(rerank_threshold),
                duckdb_router=duckdb_router,
                answer_generator=answer_generator,
            )
            app.state.api_keys = ApiKeyService(pool)
            if rate_limiter is None:
                valkey = Redis.from_url(
                    os.getenv("VALKEY_URL", "redis://localhost:6379/0"),
                    socket_timeout=1.0, socket_connect_timeout=1.0,
                )
                app.state.rate_limiter = RateLimiter(valkey)
                app.state.owned_valkey = valkey
            else:
                app.state.rate_limiter = rate_limiter
                app.state.owned_valkey = None
            app.state.line_webhook = LineWebhookService(
                pool,
                line_content_fetcher or HttpxLineContentFetcher(),
                receipt_inspector or StubReceiptInspectorAdapter(),
            )
            yield
        finally:
            if app.state.owned_valkey is not None:
                await app.state.owned_valkey.aclose()
            if qdrant_store is not None and close_qdrant_client:
                await asyncio.to_thread(qdrant_store.client.close)
            await pool.close()

    app = FastAPI(title="DocGuru Storage API", lifespan=lifespan)
    cors_origins = os.getenv(
        "CORS_ALLOW_ORIGINS",
        "http://localhost:3000,http://localhost:5173,http://127.0.0.1:3000,http://127.0.0.1:5173",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin.strip() for origin in cors_origins.split(",") if origin.strip()],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return JSONResponse(status_code=400, content={"error": "INVALID_REQUEST"})

    @app.exception_handler(AuthTokenSecretUnavailable)
    async def auth_token_secret_unavailable(_request, _error):
        return JSONResponse(status_code=503, content={"error": "AUTH_TOKEN_SECRET_UNAVAILABLE"})

    async def authenticated_user(authorization: str | None):
        auth_token_secret()
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="AUTHENTICATION_REQUIRED")
        claims = verify_token(authorization[7:])
        if claims is None:
            raise HTTPException(status_code=401, detail="INVALID_BEARER_TOKEN")
        async with app.state.pool.acquire() as connection:
            user = await connection.fetchrow(
                "SELECT user_id, email FROM users WHERE user_id=$1", claims["sub"]
            )
        if user is None:
            raise HTTPException(status_code=401, detail="INVALID_BEARER_TOKEN")
        return dict(user)

    async def current_user(authorization: Annotated[str | None, Header()] = None):
        return await authenticated_user(authorization)

    async def tenant_membership(tenant_id: str, user: dict):
        async with app.state.pool.acquire() as connection:
            member = await connection.fetchrow(
                "SELECT role FROM tenant_members WHERE tenant_id=$1 AND user_id=$2",
                tenant_id, user["user_id"],
            )
            exists = await connection.fetchval(
                "SELECT EXISTS(SELECT 1 FROM tenant_quotas WHERE tenant_id=$1)", tenant_id
            )
        if not exists:
            raise HTTPException(status_code=404, detail="TENANT_NOT_FOUND")
        if member is None:
            raise HTTPException(status_code=403, detail="TENANT_ACCESS_DENIED")
        return member["role"]

    async def require_tenant_role(tenant_id: str, user: dict, roles: set[str] | None = None):
        role = await tenant_membership(tenant_id, user)
        if roles is not None and role not in roles:
            raise HTTPException(status_code=403, detail="TENANT_ROLE_FORBIDDEN")
        return role

    @app.post("/v1/auth/signup", status_code=201)
    async def signup(request: SignupRequest):
        auth_token_secret()
        email = request.email.strip().lower()
        if "@" not in email:
            raise HTTPException(status_code=400, detail="INVALID_EMAIL")
        async with app.state.pool.acquire() as connection:
            async with connection.transaction():
                try:
                    user = await connection.fetchrow(
                        "INSERT INTO users (email,password_hash) VALUES ($1,$2) RETURNING user_id,email",
                        email, hash_password(request.password),
                    )
                except asyncpg.UniqueViolationError:
                    raise HTTPException(status_code=409, detail="EMAIL_ALREADY_REGISTERED")
                await connection.execute(
                    "UPDATE tenant_members SET user_id=$2 WHERE lower(email)=$1 AND user_id IS NULL",
                    email, user["user_id"],
                )
                if request.tenant_id:
                    quota_exists = await connection.fetchval(
                        "SELECT EXISTS(SELECT 1 FROM tenant_quotas WHERE tenant_id=$1)", request.tenant_id
                    )
                    if not quota_exists:
                        raise HTTPException(status_code=404, detail="TENANT_NOT_FOUND")
                    member = await connection.fetchrow(
                        "SELECT role FROM tenant_members WHERE tenant_id=$1 AND user_id=$2",
                        request.tenant_id, user["user_id"],
                    )
                    if member is None:
                        member_count = await connection.fetchval(
                            "SELECT count(*) FROM tenant_members WHERE tenant_id=$1", request.tenant_id
                        )
                        if member_count:
                            raise HTTPException(status_code=403, detail="TENANT_INVITATION_REQUIRED")
                        await connection.execute(
                            "INSERT INTO tenant_members(tenant_id,email,user_id,role) VALUES($1,$2,$3,'owner')",
                            request.tenant_id, email, user["user_id"],
                        )
        return {"access_token": issue_token(str(user["user_id"]), email), "token_type": "bearer",
                "user": {"user_id": str(user["user_id"]), "email": email}}

    @app.post("/v1/auth/login")
    async def login(request: LoginRequest):
        auth_token_secret()
        async with app.state.pool.acquire() as connection:
            user = await connection.fetchrow(
                "SELECT user_id,email,password_hash FROM users WHERE lower(email)=$1",
                request.email.strip().lower(),
            )
        if user is None or not verify_password(request.password, user["password_hash"]):
            raise HTTPException(status_code=401, detail="INVALID_CREDENTIALS")
        return {"access_token": issue_token(str(user["user_id"]), user["email"]),
                "token_type": "bearer", "user": {"user_id": str(user["user_id"]), "email": user["email"]}}

    @app.get("/v1/auth/me")
    async def get_me(authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        async with app.state.pool.acquire() as connection:
            rows = await connection.fetch(
                "SELECT tm.tenant_id,tm.role FROM tenant_members tm WHERE tm.user_id=$1 ORDER BY tm.tenant_id",
                user["user_id"],
            )
        return {"user_id": str(user["user_id"]), "email": user["email"],
                "memberships": [dict(row) for row in rows]}

    @app.get("/v1/tenants/{tenant_id}/documents")
    async def list_documents(tenant_id: str, limit: int = Query(default=50, ge=1, le=500),
                             offset: int = Query(default=0, ge=0),
                             project_id: str | None = None,
                             user: dict = Depends(current_user)):
        await require_tenant_role(tenant_id, user)
        async with app.state.pool.acquire() as connection:
            quota = await connection.fetchrow(
                "SELECT storage_used_bytes,storage_limit_bytes FROM tenant_quotas WHERE tenant_id=$1", tenant_id
            )
            rows = await connection.fetch(
                """SELECT file_id,filename,size_bytes,current_version,content_hash,
                          project_id,
                          allowed_roles,updated_at FROM documents
                   WHERE tenant_id=$1 AND is_deleted=FALSE
                     AND ($2::text IS NULL OR project_id=$2)
                   ORDER BY updated_at DESC,file_id LIMIT $3 OFFSET $4""", tenant_id, project_id, limit, offset
            )
        return {"documents": [{"file_id": r["file_id"], "filename": r["filename"],
                               "size_bytes": r["size_bytes"], "file_version": r["current_version"],
                               "content_hash": r["content_hash"].strip(),
                               "project_id": r["project_id"],
                               "allowed_roles": r["allowed_roles"], "updated_at": r["updated_at"]}
                              for r in rows], **dict(quota)}

    @app.get("/v1/tenants/{tenant_id}/projects")
    async def list_projects(tenant_id: str, authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        role = await tenant_membership(tenant_id, user)
        async with app.state.pool.acquire() as connection:
            rows = await connection.fetch(
                """SELECT project_id,tenant_id,owner_user_id,name,description,visibility,created_at,updated_at
                   FROM projects WHERE tenant_id=$1 AND
                     (owner_user_id=$2 OR visibility='shared' OR $3 IN ('owner','admin'))
                   ORDER BY updated_at DESC""", tenant_id, user["user_id"], role
            )
        own = [dict(row) for row in rows if row["owner_user_id"] == user["user_id"]]
        shared = [dict(row) for row in rows if row["owner_user_id"] != user["user_id"]]
        return {"projects": own + shared, "your_projects": own, "shared_projects": shared}

    @app.post("/v1/tenants/{tenant_id}/projects", status_code=201)
    async def create_project(tenant_id: str, request: ProjectRequest,
                             authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        await tenant_membership(tenant_id, user)
        async with app.state.pool.acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """INSERT INTO projects(tenant_id,owner_user_id,name,description,visibility)
                       VALUES($1,$2,$3,$4,$5) RETURNING *""", tenant_id, user["user_id"],
                    request.name.strip(), request.description, request.visibility
                )
                await connection.execute("INSERT INTO project_settings(project_id) VALUES($1)", row["project_id"])
        return dict(row)

    @app.patch("/v1/tenants/{tenant_id}/projects/{project_id}")
    async def update_project(tenant_id: str, project_id: str, request: ProjectPatchRequest,
                             authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        role = await tenant_membership(tenant_id, user)
        async with app.state.pool.acquire() as connection:
            current = await connection.fetchrow(
                "SELECT * FROM projects WHERE tenant_id=$1 AND project_id=$2", tenant_id, project_id
            )
            if current is None:
                row = None
            elif current["owner_user_id"] != user["user_id"] and role not in {"owner", "admin"}:
                row = None
            else:
                changes = request.model_dump(exclude_unset=True, exclude_none=True)
                row = await connection.fetchrow(
                    """UPDATE projects SET name=$3,description=$4,visibility=$5,updated_at=now()
                       WHERE tenant_id=$1 AND project_id=$2 RETURNING *""", tenant_id, project_id,
                    changes.get("name", current["name"]), changes.get("description", current["description"]),
                    changes.get("visibility", current["visibility"]),
                )
        if row is None:
            raise HTTPException(status_code=404, detail="PROJECT_NOT_FOUND")
        return dict(row)

    @app.delete("/v1/tenants/{tenant_id}/projects/{project_id}", status_code=204)
    async def delete_project(tenant_id: str, project_id: str,
                             authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        role = await tenant_membership(tenant_id, user)
        async with app.state.pool.acquire() as connection:
            result = await connection.execute(
                "DELETE FROM projects WHERE tenant_id=$1 AND project_id=$2 AND (owner_user_id=$3 OR $4 IN ('owner','admin'))",
                tenant_id, project_id, user["user_id"], role,
            )
        if result.endswith(" 0"):
            raise HTTPException(status_code=404, detail="PROJECT_NOT_FOUND")

    @app.get("/v1/tenants/{tenant_id}/members")
    async def list_members(tenant_id: str, authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        await tenant_membership(tenant_id, user)
        async with app.state.pool.acquire() as connection:
            rows = await connection.fetch(
                "SELECT email,role,user_id,created_at FROM tenant_members WHERE tenant_id=$1 ORDER BY email",
                tenant_id,
            )
        return {"members": [dict(row) for row in rows]}

    @app.post("/v1/tenants/{tenant_id}/members", status_code=201)
    async def invite_member(tenant_id: str, request: MemberRequest,
                            authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        role = await tenant_membership(tenant_id, user)
        if role not in {"owner", "admin"}:
            raise HTTPException(status_code=403, detail="ADMIN_REQUIRED")
        email = request.email.strip().lower()
        async with app.state.pool.acquire() as connection:
            invited = await connection.fetchrow("SELECT user_id FROM users WHERE lower(email)=$1", email)
            row = await connection.fetchrow(
                """INSERT INTO tenant_members(tenant_id,email,user_id,role) VALUES($1,$2,$3,$4)
                   ON CONFLICT(tenant_id,email) DO UPDATE SET user_id=EXCLUDED.user_id,role=EXCLUDED.role
                   RETURNING email,role,user_id,created_at""", tenant_id, email,
                invited["user_id"] if invited else None, request.role,
            )
        return dict(row)

    @app.patch("/v1/tenants/{tenant_id}/members/{email}")
    async def update_member(tenant_id: str, email: str, request: MemberPatchRequest,
                            authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        role = await tenant_membership(tenant_id, user)
        if role not in {"owner", "admin"}:
            raise HTTPException(status_code=403, detail="ADMIN_REQUIRED")
        async with app.state.pool.acquire() as connection:
            row = await connection.fetchrow(
                "UPDATE tenant_members SET role=$3 WHERE tenant_id=$1 AND lower(email)=lower($2) AND role<>'owner' RETURNING email,role,user_id,created_at",
                tenant_id, email, request.role,
            )
        if row is None:
            raise HTTPException(status_code=404, detail="MEMBER_NOT_FOUND")
        return dict(row)

    @app.delete("/v1/tenants/{tenant_id}/members/{email}", status_code=204)
    async def delete_member(tenant_id: str, email: str,
                            authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        role = await tenant_membership(tenant_id, user)
        if role not in {"owner", "admin"}:
            raise HTTPException(status_code=403, detail="ADMIN_REQUIRED")
        async with app.state.pool.acquire() as connection:
            result = await connection.execute(
                "DELETE FROM tenant_members WHERE tenant_id=$1 AND lower(email)=lower($2) AND role<>'owner'",
                tenant_id, email,
            )
        if result.endswith(" 0"):
            raise HTTPException(status_code=404, detail="MEMBER_NOT_FOUND")

    @app.get("/v1/tenants/{tenant_id}/chat-logs")
    async def list_chat_logs(tenant_id: str, limit: int = Query(default=50, ge=1, le=500),
                             offset: int = Query(default=0, ge=0), project_id: str | None = None,
                             authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        await tenant_membership(tenant_id, user)
        async with app.state.pool.acquire() as connection:
            rows = await connection.fetch(
                """SELECT id AS chat_id,user_id,session_id,project_id,question,answer,dislike,abstained,
                          top_score,threshold,created_at FROM chat_history
                   WHERE tenant_id=$1 AND ($2::text IS NULL OR project_id=$2)
                   ORDER BY created_at DESC,id DESC LIMIT $3 OFFSET $4""",
                tenant_id, project_id, limit, offset,
            )
            total = await connection.fetchval(
                "SELECT count(*) FROM chat_history WHERE tenant_id=$1 AND ($2::text IS NULL OR project_id=$2)",
                tenant_id, project_id,
            )
        return {"chat_logs": [dict(row) for row in rows], "total": total,
                "limit": limit, "offset": offset}

    @app.patch("/v1/tenants/{tenant_id}/chat-logs/{chat_id}/dislike")
    async def set_chat_dislike(tenant_id: str, chat_id: int, request: DislikeRequest = DislikeRequest(),
                               authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        await tenant_membership(tenant_id, user)
        async with app.state.pool.acquire() as connection:
            row = await connection.fetchrow(
                """UPDATE chat_history SET dislike=COALESCE($3,NOT dislike)
                   WHERE tenant_id=$1 AND id=$2 RETURNING id AS chat_id,dislike""",
                tenant_id, chat_id, request.dislike,
            )
        if row is None:
            raise HTTPException(status_code=404, detail="CHAT_LOG_NOT_FOUND")
        return dict(row)

    @app.delete("/v1/tenants/{tenant_id}/chat-logs")
    async def delete_chat_logs(tenant_id: str, project_id: str | None = None,
                               authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        await tenant_membership(tenant_id, user)
        async with app.state.pool.acquire() as connection:
            result = await connection.execute(
                "DELETE FROM chat_history WHERE tenant_id=$1 AND ($2::text IS NULL OR project_id=$2)",
                tenant_id, project_id,
            )
        return {"deleted_count": int(result.rsplit(" ", 1)[-1])}

    async def visible_project(tenant_id: str, project_id: str, user: dict, role: str):
        async with app.state.pool.acquire() as connection:
            row = await connection.fetchrow(
                "SELECT * FROM projects WHERE tenant_id=$1 AND project_id=$2", tenant_id, project_id
            )
        if row is None:
            raise HTTPException(status_code=404, detail="PROJECT_NOT_FOUND")
        if row["owner_user_id"] != user["user_id"] and row["visibility"] != "shared" and role not in {"owner", "admin"}:
            raise HTTPException(status_code=403, detail="PROJECT_ACCESS_DENIED")
        return row

    @app.get("/v1/tenants/{tenant_id}/projects/{project_id}/settings")
    async def get_project_settings(tenant_id: str, project_id: str,
                                   authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        role = await tenant_membership(tenant_id, user)
        await visible_project(tenant_id, project_id, user, role)
        async with app.state.pool.acquire() as connection:
            row = await connection.fetchrow(
                "SELECT system_prompt,answer_language,top_k,threshold,memory_enabled,memory_turns,updated_at FROM project_settings WHERE project_id=$1",
                project_id,
            )
        return dict(row)

    @app.patch("/v1/tenants/{tenant_id}/projects/{project_id}/settings")
    async def patch_project_settings(tenant_id: str, project_id: str, request: ProjectSettingsRequest,
                                     authorization: Annotated[str | None, Header()] = None):
        user = await authenticated_user(authorization)
        role = await tenant_membership(tenant_id, user)
        project = await visible_project(tenant_id, project_id, user, role)
        if project["owner_user_id"] != user["user_id"] and role not in {"owner", "admin"}:
            raise HTTPException(status_code=403, detail="PROJECT_OWNER_REQUIRED")
        allowed = {"system_prompt", "answer_language", "top_k", "threshold", "memory_enabled", "memory_turns"}
        changes = request.model_dump(exclude_unset=True, exclude_none=True)
        if not changes:
            return await get_project_settings(tenant_id, project_id, authorization)
        async with app.state.pool.acquire() as connection:
            current = await connection.fetchrow("SELECT * FROM project_settings WHERE project_id=$1", project_id)
            values = {key: changes.get(key, current[key]) for key in allowed}
            row = await connection.fetchrow(
                """UPDATE project_settings SET system_prompt=$2,answer_language=$3,top_k=$4,
                   threshold=$5,memory_enabled=$6,memory_turns=$7,updated_at=now()
                   WHERE project_id=$1 RETURNING system_prompt,answer_language,top_k,threshold,
                   memory_enabled,memory_turns,updated_at""", project_id, values["system_prompt"],
                values["answer_language"], values["top_k"], values["threshold"],
                values["memory_enabled"], values["memory_turns"],
            )
        return dict(row)

    @app.post("/v1/tenants", status_code=201)
    async def create_tenant(request: TenantRequest):
        try:
            return await app.state.storage.create_tenant(
                request.tenant_id, request.storage_limit_bytes,
                plan_type=request.plan_type,
                query_limit_monthly=request.query_limit_monthly,
            )
        except InvalidTenant as error:
            return JSONResponse(status_code=400, content={"error": "INVALID_TENANT"})

    @app.post("/v1/tenants/{tenant_id}/documents")
    async def upload_document(
        tenant_id: str,
        file_id: str = Form(..., min_length=1),
        file: UploadFile = File(...),
        allowed_roles: list[str] = Form(default=["public"]),
        project_id: str | None = Form(default=None),
        user: dict = Depends(current_user),
    ):
        await require_tenant_role(tenant_id, user, {"owner", "admin", "manager"})
        content = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(content) > MAX_UPLOAD_BYTES:
            return JSONResponse(status_code=413, content={"error": "UPLOAD_TOO_LARGE"})
        try:
            result = await app.state.storage.upload_document(
                tenant_id, file_id, file.filename or "", content, allowed_roles, project_id
            )
        except TenantNotFound as error:
            return JSONResponse(status_code=404, content={"error": "TENANT_NOT_FOUND"})
        except QuotaExceeded:
            return JSONResponse(status_code=413, content={"error": "STORAGE_QUOTA_EXCEEDED"})
        except EmbedderUnavailable:
            return JSONResponse(status_code=503, content={"error": "EMBEDDER_UNAVAILABLE"})
        except OverflowError as error:
            return JSONResponse(status_code=413, content={"error": str(error)})
        except ValueError as error:
            code = str(error)
            status = 415 if code == "UNSUPPORTED_FILE_TYPE" else 400
            return JSONResponse(status_code=status, content={"error": code})
        return JSONResponse(
            status_code=200 if result["action"] == "SKIP_REEMBED" else 201,
            content=result,
        )

    @app.delete("/v1/tenants/{tenant_id}/documents/{file_id}")
    async def delete_document(tenant_id: str, file_id: str, user: dict = Depends(current_user)):
        await require_tenant_role(tenant_id, user, {"owner", "admin", "manager"})
        try:
            return await app.state.storage.delete_document(tenant_id, file_id)
        except (TenantNotFound, DocumentNotFound) as error:
            code = "TENANT_NOT_FOUND" if isinstance(error, TenantNotFound) else "DOCUMENT_NOT_FOUND"
            return JSONResponse(status_code=404, content={"error": code})

    @app.get("/v1/tenants/{tenant_id}/quota")
    async def get_quota(tenant_id: str, user: dict = Depends(current_user)):
        try:
            await require_tenant_role(tenant_id, user)
        except HTTPException as error:
            if error.status_code == 404:
                return JSONResponse(status_code=404, content={"error": "TENANT_NOT_FOUND"})
            raise
        try:
            return await app.state.storage.get_quota(tenant_id)
        except TenantNotFound as error:
            return JSONResponse(status_code=404, content={"error": "TENANT_NOT_FOUND"})

    @app.post("/v1/tenants/{tenant_id}/api-keys", status_code=201)
    async def create_api_key(tenant_id: str, request: ApiKeyRequest, user: dict = Depends(current_user)):
        await require_tenant_role(tenant_id, user, {"owner", "admin"})
        try:
            return await app.state.api_keys.create(tenant_id, request.scopes)
        except ApiKeyNotFound:
            return JSONResponse(status_code=404, content={"error": "TENANT_NOT_FOUND"})
        except InvalidApiKeyScopes:
            return JSONResponse(status_code=400, content={"error": "INVALID_SCOPES"})

    @app.get("/v1/tenants/{tenant_id}/api-keys")
    async def list_api_keys(tenant_id: str, user: dict = Depends(current_user)):
        await require_tenant_role(tenant_id, user, {"owner", "admin"})
        return await app.state.api_keys.list(tenant_id)

    @app.post("/v1/tenants/{tenant_id}/api-keys/{key_id}/revoke")
    async def revoke_api_key(tenant_id: str, key_id: str, user: dict = Depends(current_user)):
        await require_tenant_role(tenant_id, user, {"owner", "admin"})
        try:
            await app.state.api_keys.revoke(tenant_id, key_id)
        except ApiKeyNotFound:
            return JSONResponse(status_code=404, content={"error": "API_KEY_NOT_FOUND"})
        return {"revoked": True}

    @app.delete("/v1/tenants/{tenant_id}/api-keys/{key_id}", status_code=204)
    async def delete_api_key(tenant_id: str, key_id: str, user: dict = Depends(current_user)):
        await require_tenant_role(tenant_id, user, {"owner", "admin"})
        try:
            await app.state.api_keys.delete(tenant_id, key_id)
        except ApiKeyNotFound:
            return JSONResponse(status_code=404, content={"error": "API_KEY_NOT_FOUND"})

    async def lookup_api_key(x_api_key: str | None):
        if not x_api_key:
            raise HTTPException(status_code=401, detail="INVALID_API_KEY")
        key = await app.state.api_keys.verify(x_api_key)
        if key is None:
            raise HTTPException(status_code=401, detail="INVALID_API_KEY")
        return key

    async def verify_api_key(x_api_key: Annotated[str | None, Header()] = None):
        return await lookup_api_key(x_api_key)

    def require_scope(scope: str):
        async def dependency(key=Depends(verify_api_key)):
            if scope not in key["scopes"]:
                raise HTTPException(status_code=403, detail="INSUFFICIENT_SCOPE")
            return key
        return dependency

    def set_rate_headers(response: Response, decision) -> None:
        response.headers["X-RateLimit-Limit"] = str(decision.limit)
        response.headers["X-RateLimit-Remaining"] = str(decision.remaining)
        response.headers["X-RateLimit-Reset"] = str(decision.reset_after)
        if decision.backend == "memory-fallback":
            response.headers["X-RateLimit-Backend"] = "memory-fallback"

    async def authenticate_query_key(x_api_key: str | None):
        key = await lookup_api_key(x_api_key)
        if "query" not in key["scopes"]:
            raise HTTPException(status_code=403, detail="INSUFFICIENT_SCOPE")
        return key

    async def apply_query_rate_limit(key, response: Response):
        decision = await app.state.rate_limiter.allow(key["key_id"])
        set_rate_headers(response, decision)
        if not decision.allowed:
            raise HTTPException(
                status_code=429, detail="RATE_LIMIT_EXCEEDED",
                headers={
                    "X-RateLimit-Limit": str(decision.limit),
                    "X-RateLimit-Remaining": str(decision.remaining),
                    "X-RateLimit-Reset": str(decision.reset_after),
                    "Retry-After": str(decision.reset_after),
                    **({"X-RateLimit-Backend": decision.backend} if decision.backend == "memory-fallback" else {}),
                },
            )
        return key

    async def enforce_query_key_tenant(key, tenant_id: str, response: Response):
        if key["tenant_id"] != tenant_id:
            raise HTTPException(status_code=403, detail="TENANT_MISMATCH")
        return await apply_query_rate_limit(key, response)

    async def authorize_query_key(x_api_key: str | None, tenant_id: str, response: Response):
        key = await authenticate_query_key(x_api_key)
        return await enforce_query_key_tenant(key, tenant_id, response)

    async def execute_mcp_tool(name: str, arguments: dict):
        try:
            return await call_mcp_tool(app.state.query, name, arguments)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except QueryTenantNotFound as error:
            raise HTTPException(status_code=404, detail="TENANT_NOT_FOUND") from error
        except QueryQuotaExceeded as error:
            raise HTTPException(status_code=429, detail="QUERY_QUOTA_EXCEEDED") from error

    @app.get("/mcp/tools")
    async def mcp_tools(tenant_id: str, response: Response, x_api_key: Annotated[str | None, Header()] = None):
        await authorize_query_key(x_api_key, tenant_id, response)
        return list_mcp_tools()

    @app.post("/mcp/tools/call")
    async def mcp_tool_call(request: Request, response: Response, x_api_key: Annotated[str | None, Header()] = None):
        payload = await request.json()
        arguments = payload.get("arguments") if isinstance(payload, dict) else None
        await authorize_query_key(x_api_key, arguments.get("tenant_id", "") if isinstance(arguments, dict) else "", response)
        if not isinstance(arguments, dict):
            raise HTTPException(status_code=400, detail="INVALID_ARGUMENTS")
        return await execute_mcp_tool(payload.get("name", ""), arguments)

    @app.post("/mcp")
    async def mcp_json_rpc(request: Request, response: Response, x_api_key: Annotated[str | None, Header()] = None):
        key = await authenticate_query_key(x_api_key)
        try:
            payload = await request.json()
        except (ValueError, UnicodeDecodeError):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or "id" not in payload:
            request_id = payload.get("id") if isinstance(payload, dict) else None
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32600, "message": "Invalid Request"}}
        method = payload.get("method")
        params = payload.get("params") or {}
        if not isinstance(params, dict):
            return {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32602, "message": "Invalid params"}}
        arguments = params.get("arguments")
        if method == "tools/call":
            if not isinstance(arguments, dict):
                return {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32602, "message": "Invalid params"}}
            tenant_id = arguments.get("tenant_id", "")
            if params.get("tenant_id") is not None and params["tenant_id"] != tenant_id:
                raise HTTPException(status_code=403, detail="TENANT_MISMATCH")
        else:
            if method not in {"tools/list", "tools/call"}:
                if params.get("tenant_id") is not None:
                    await enforce_query_key_tenant(key, params["tenant_id"], response)
                else:
                    await apply_query_rate_limit(key, response)
                return {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32601, "message": "Method not found"}}
            tenant_id = params.get("tenant_id", "")
        await enforce_query_key_tenant(key, tenant_id, response)
        if method == "tools/list":
            result = list_mcp_tools()
        elif method == "tools/call":
            try:
                result = await call_mcp_tool(app.state.query, params.get("name", ""), arguments)
            except ValueError as error:
                code = -32601 if str(error) == "UNKNOWN_TOOL" else -32602
                message = "Method not found" if code == -32601 else "Invalid params"
                return {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": code, "message": message}}
            except QueryTenantNotFound:
                return {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32000, "message": "Tenant not found"}}
            except QueryQuotaExceeded:
                return {"jsonrpc": "2.0", "id": payload["id"], "error": {"code": -32000, "message": "Query quota exceeded"}}
        return {"jsonrpc": "2.0", "id": payload["id"], "result": result}

    @app.get("/v1/protected/ping")
    async def protected_ping(_key=Depends(require_scope("query"))):
        return {"status": "ok"}

    @app.get("/v1/protected/admin")
    async def protected_admin(_key=Depends(require_scope("admin"))):
        return {"status": "ok"}

    @app.post("/webhooks/line")
    async def line_webhook(request: Request, background_tasks: BackgroundTasks):
        secret = os.getenv("LINE_CHANNEL_SECRET")
        signature = request.headers.get("X-Line-Signature")
        body = await request.body()
        if not secret or not signature:
            return JSONResponse(status_code=401, content={"error": "INVALID_LINE_SIGNATURE"})
        expected = base64.b64encode(
            hmac.digest(secret.encode("utf-8"), body, "sha256")
        ).decode("ascii")
        if not hmac.compare_digest(expected, signature):
            return JSONResponse(status_code=401, content={"error": "INVALID_LINE_SIGNATURE"})
        try:
            payload = json.loads(body)
            if not isinstance(payload, dict) or not isinstance(payload.get("events", []), list):
                raise ValueError("Invalid LINE event payload")
            jobs = await app.state.line_webhook.enqueue(payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JSONResponse(status_code=400, content={"error": "INVALID_PAYLOAD"})
        except ValueError:
            return JSONResponse(status_code=400, content={"error": "LINE_DESTINATION_NOT_MAPPED"})
        for job in jobs:
            if job["created"]:
                background_tasks.add_task(app.state.line_webhook.process, job)
        return {"accepted": True, "jobs": [
            {"job_id": job["job_id"], "status": job["status"]} for job in jobs
        ]}

    @app.get("/v1/tenants/{tenant_id}/line-jobs/{job_id}")
    async def get_line_job(tenant_id: str, job_id: str):
        try:
            job = await app.state.line_webhook.get_job(tenant_id, str(UUID(job_id)))
        except ValueError:
            job = None
        if job is None:
            return JSONResponse(status_code=404, content={"error": "LINE_JOB_NOT_FOUND"})
        return job

    @app.post("/v1/query")
    async def query(request: QueryRequest, response: Response, x_api_key: Annotated[str | None, Header()] = None,
                    authorization: Annotated[str | None, Header()] = None):
        if x_api_key:
            await authorize_query_key(x_api_key, request.tenant_id, response)
        settings = {}
        effective_user_roles = request.user_roles
        effective_user_id = request.user_id
        if request.project_id:
            user = await authenticated_user(authorization)
            role = await tenant_membership(request.tenant_id, user)
            effective_user_roles = [role]
            effective_user_id = str(user["user_id"])
            await visible_project(request.tenant_id, request.project_id, user, role)
            async with app.state.pool.acquire() as connection:
                settings = dict(await connection.fetchrow(
                    "SELECT system_prompt,answer_language,top_k,threshold,memory_enabled,memory_turns FROM project_settings WHERE project_id=$1",
                    request.project_id,
                ))
        try:
            result = await app.state.query.query(
                tenant_id=request.tenant_id,
                question=request.question,
                user_id=effective_user_id,
                session_id=request.session_id,
                user_roles=effective_user_roles,
                file_path_prefix=request.file_path_prefix,
                limit=request.limit if request.limit is not None else settings.get("top_k", 10),
                threshold=request.threshold if request.threshold is not None else settings.get("threshold"),
                project_id=request.project_id,
                system_prompt=request.system_prompt if request.system_prompt is not None else settings.get("system_prompt"),
                answer_language=request.answer_language if request.answer_language is not None else settings.get("answer_language"),
                memory_enabled=request.memory_enabled if request.memory_enabled is not None else settings.get("memory_enabled"),
                memory_turns=request.memory_turns if request.memory_turns is not None else settings.get("memory_turns"),
            )
            return result
        except QueryTenantNotFound:
            return JSONResponse(status_code=404, content={"error": "TENANT_NOT_FOUND"})
        except QueryQuotaExceeded:
            return JSONResponse(status_code=429, content={"error": "QUERY_QUOTA_EXCEEDED"})
        except EmbedderUnavailable:
            return JSONResponse(status_code=503, content={"error": "EMBEDDER_UNAVAILABLE"})
        except RuntimeError as error:
            if "embedder" in str(error).lower() or "embed" in str(error).lower():
                return JSONResponse(status_code=503, content={"error": "EMBEDDER_UNAVAILABLE"})
            raise

    @app.get("/v1/tenants/{tenant_id}/chat-logs/export")
    async def export_chat_logs(
        tenant_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        dislike: bool | None = None,
        limit: int = Query(default=1000, ge=1, le=10000),
        offset: int = Query(default=0, ge=0),
    ):
        try:
            await app.state.storage.get_quota(tenant_id)
        except TenantNotFound:
            return JSONResponse(status_code=404, content={"error": "TENANT_NOT_FOUND"})

        async def csv_stream():
            buffer = io.StringIO(newline="")
            buffer.write("\ufeff")
            writer = csv.writer(buffer, lineterminator="\r\n")
            writer.writerow(("Date", "Dislike", "Question", "Answer"))
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate(0)
            async for row in app.state.query.export_chat_logs(
                tenant_id=tenant_id, start_date=start_date, end_date=end_date,
                dislike=dislike, limit=limit, offset=offset,
            ):
                values = [row["created_at"].isoformat(), row["dislike"],
                          _neutralize_csv(row["question"]), _neutralize_csv(row["answer"])]
                writer.writerow(values)
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate(0)

        return StreamingResponse(csv_stream(), media_type="text/csv; charset=utf-8")

    return app


def _neutralize_csv(value: str) -> str:
    if value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


app = create_app("postgresql://docguru:docguru_local@localhost:5432/docguru")
