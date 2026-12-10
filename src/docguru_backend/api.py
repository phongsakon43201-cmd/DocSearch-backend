from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI, File, Form, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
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


class TenantRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=200)
    storage_limit_bytes: int = Field(ge=0)


def create_app(database_url: str, qdrant_store: QdrantStore | None = None) -> FastAPI:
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
                request.tenant_id, request.storage_limit_bytes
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

    return app


app = create_app("postgresql://docguru:docguru_local@localhost:5432/docguru")
