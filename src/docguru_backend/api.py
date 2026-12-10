from __future__ import annotations

import asyncio
import csv
import io
from contextlib import asynccontextmanager
from datetime import date

import asyncpg
from fastapi import FastAPI, File, Form, Query, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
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


def create_app(
    database_url: str,
    qdrant_store: QdrantStore | None = None,
    *,
    rerank_threshold: float = 0.01,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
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
            yield
        finally:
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

    @app.post("/v1/query")
    async def query(request: QueryRequest):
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
