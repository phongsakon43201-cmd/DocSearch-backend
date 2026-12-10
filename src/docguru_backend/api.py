from __future__ import annotations

import asyncio
import base64
import csv
import hmac
import io
import json
import os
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
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field

from docguru_backend.qdrant_store import QdrantStore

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
    QueryQuotaExceeded,
    QueryService,
    QueryTenantNotFound,
)
from docguru_backend.rerank_client import RerankClient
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
    limit: int = Field(default=10, ge=1, le=100)


class ApiKeyRequest(BaseModel):
    scopes: list[str] = Field(default_factory=lambda: ["query"], min_length=1)


def create_app(
    database_url: str,
    qdrant_store: QdrantStore | None = None,
    *,
    rerank_threshold: float = 0.01,
    line_content_fetcher: LineContentFetcher | None = None,
    receipt_inspector: ReceiptInspectorAdapter | None = None,
    rate_limiter: RateLimiter | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.owned_valkey = None
        pool = await asyncpg.create_pool(database_url, min_size=1, max_size=10)
        try:
            async with pool.acquire() as connection:
                await connection.execute(migration_sql())
            app.state.pool = pool
            if qdrant_store is not None:
                await asyncio.to_thread(qdrant_store.initialize)
            app.state.storage = StorageService(pool, qdrant_store=qdrant_store)
            app.state.query = QueryService(
                pool, qdrant_store, reranker=RerankClient(rerank_threshold)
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
            await pool.close()

    app = FastAPI(title="DocGuru Storage API", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return JSONResponse(status_code=400, content={"error": "INVALID_REQUEST"})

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
    ):
        content = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(content) > MAX_UPLOAD_BYTES:
            return JSONResponse(status_code=413, content={"error": "UPLOAD_TOO_LARGE"})
        try:
            result = await app.state.storage.upload_document(
                tenant_id, file_id, file.filename or "", content
            )
        except TenantNotFound as error:
            return JSONResponse(status_code=404, content={"error": "TENANT_NOT_FOUND"})
        except QuotaExceeded:
            return JSONResponse(status_code=413, content={"error": "STORAGE_QUOTA_EXCEEDED"})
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
    async def delete_document(tenant_id: str, file_id: str):
        try:
            return await app.state.storage.delete_document(tenant_id, file_id)
        except (TenantNotFound, DocumentNotFound) as error:
            code = "TENANT_NOT_FOUND" if isinstance(error, TenantNotFound) else "DOCUMENT_NOT_FOUND"
            return JSONResponse(status_code=404, content={"error": code})

    @app.get("/v1/tenants/{tenant_id}/quota")
    async def get_quota(tenant_id: str):
        try:
            return await app.state.storage.get_quota(tenant_id)
        except TenantNotFound as error:
            return JSONResponse(status_code=404, content={"error": "TENANT_NOT_FOUND"})

    @app.post("/v1/tenants/{tenant_id}/api-keys", status_code=201)
    async def create_api_key(tenant_id: str, request: ApiKeyRequest):
        try:
            return await app.state.api_keys.create(tenant_id, request.scopes)
        except ApiKeyNotFound:
            return JSONResponse(status_code=404, content={"error": "TENANT_NOT_FOUND"})
        except InvalidApiKeyScopes:
            return JSONResponse(status_code=400, content={"error": "INVALID_SCOPES"})

    @app.get("/v1/tenants/{tenant_id}/api-keys")
    async def list_api_keys(tenant_id: str):
        return await app.state.api_keys.list(tenant_id)

    @app.post("/v1/tenants/{tenant_id}/api-keys/{key_id}/revoke")
    async def revoke_api_key(tenant_id: str, key_id: str):
        try:
            await app.state.api_keys.revoke(tenant_id, key_id)
        except ApiKeyNotFound:
            return JSONResponse(status_code=404, content={"error": "API_KEY_NOT_FOUND"})
        return {"revoked": True}

    @app.delete("/v1/tenants/{tenant_id}/api-keys/{key_id}", status_code=204)
    async def delete_api_key(tenant_id: str, key_id: str):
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
    async def query(request: QueryRequest, response: Response, x_api_key: Annotated[str | None, Header()] = None):
        if x_api_key:
            await authorize_query_key(x_api_key, request.tenant_id, response)
        try:
            result = await app.state.query.query(
                tenant_id=request.tenant_id,
                question=request.question,
                user_id=request.user_id,
                session_id=request.session_id,
                user_roles=request.user_roles,
                file_path_prefix=request.file_path_prefix,
                limit=request.limit,
            )
            return result
        except QueryTenantNotFound:
            return JSONResponse(status_code=404, content={"error": "TENANT_NOT_FOUND"})
        except QueryQuotaExceeded:
            return JSONResponse(status_code=429, content={"error": "QUERY_QUOTA_EXCEEDED"})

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
