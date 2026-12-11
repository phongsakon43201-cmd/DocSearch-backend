from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

import asyncpg

from docguru_backend.embeddings import EmbedderUnavailable
from docguru_backend.qdrant_store import QdrantStore

SUPPORTED_EXTENSIONS = frozenset({".txt", ".docx", ".csv", ".xlsx", ".pdf", ".pst", ".md", ".html", ".htm"})
MAX_UPLOAD_BYTES = 100 * 1024 * 1024


class TenantNotFound(Exception):
    pass


class DocumentNotFound(Exception):
    pass


class QuotaExceeded(Exception):
    pass


class InvalidTenant(Exception):
    pass


class StorageService:
    """Own document lifecycle, active quota accounting, and version history."""

    def __init__(self, pool: asyncpg.Pool, qdrant_store: QdrantStore | None = None):
        self._pool = pool
        self._qdrant_store = qdrant_store

    async def create_tenant(
        self,
        tenant_id: str,
        storage_limit_bytes: int,
        *,
        plan_type: str = "cloud",
        query_limit_monthly: int | None = None,
    ) -> dict:
        if not tenant_id.strip() or storage_limit_bytes < 0:
            raise InvalidTenant
        if plan_type not in {"cloud", "on_premise"}:
            raise InvalidTenant
        if query_limit_monthly is not None and query_limit_monthly < 0:
            raise InvalidTenant
        async with self._pool.acquire() as connection:
            try:
                row = await connection.fetchrow(
                    """INSERT INTO tenant_quotas
                       (tenant_id, storage_limit_bytes, plan_type, query_limit_monthly)
                       VALUES ($1, $2, $3, $4)
                       RETURNING tenant_id, storage_limit_bytes, storage_used_bytes,
                                 plan_type, query_limit_monthly, queries_used_month""",
                    tenant_id,
                    storage_limit_bytes,
                    plan_type,
                    query_limit_monthly,
                )
            except asyncpg.UniqueViolationError as error:
                raise InvalidTenant from error
        return dict(row)

    async def upload_document(
        self, tenant_id: str, file_id: str, filename: str, content: bytes,
        allowed_roles: list[str] | None = None, project_id: str | None = None,
    ) -> dict:
        extension = Path(filename).suffix.lower()
        if extension not in SUPPORTED_EXTENSIONS:
            raise ValueError("UNSUPPORTED_FILE_TYPE")
        if not file_id.strip() or not filename.strip():
            raise ValueError("INVALID_DOCUMENT")
        if len(content) > MAX_UPLOAD_BYTES:
            raise OverflowError("UPLOAD_TOO_LARGE")

        content_hash = hashlib.sha256(content).hexdigest()
        new_size = len(content)
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                quota = await connection.fetchrow(
                    """SELECT storage_limit_bytes, storage_used_bytes
                       FROM tenant_quotas WHERE tenant_id = $1 FOR UPDATE""",
                    tenant_id,
                )
                if quota is None:
                    raise TenantNotFound

                document = await connection.fetchrow(
                    """SELECT current_version, size_bytes, content_hash, is_deleted, allowed_roles
                       FROM documents WHERE tenant_id = $1 AND file_id = $2 FOR UPDATE""",
                    tenant_id,
                    file_id,
                )
                if document and not document["is_deleted"] and document["content_hash"] == content_hash:
                    await connection.execute(
                        "UPDATE documents SET allowed_roles=$3,project_id=$4,updated_at=now() WHERE tenant_id=$1 AND file_id=$2",
                        tenant_id, file_id, allowed_roles or ["public"], project_id,
                    )
                    qdrant_unchanged = False
                    if self._qdrant_store is not None:
                        qdrant_unchanged = await asyncio.to_thread(
                            self._qdrant_store.is_unchanged,
                            tenant_id,
                            file_id,
                            content_hash,
                        )
                        roles = allowed_roles or ["public"]
                        if qdrant_unchanged and document["allowed_roles"] != roles:
                            await asyncio.to_thread(
                                self._qdrant_store.update_document_roles,
                                tenant_id, file_id, roles,
                            )
                        elif not qdrant_unchanged:
                            await asyncio.to_thread(
                                self._qdrant_store.index_document,
                                tenant_id=tenant_id,
                                doc_id=file_id,
                                version=document["current_version"],
                                content_hash=content_hash,
                                content=content,
                                filename=filename,
                            allowed_roles=allowed_roles or ["public"],
                            )
                    return {
                        "action": "SKIP_REEMBED",
                        "file_id": file_id,
                        "version": document["current_version"],
                        "content_hash": content_hash,
                        "is_unchanged": qdrant_unchanged or self._qdrant_store is None,
                    }

                old_size = (
                    document["size_bytes"]
                    if document is not None and not document["is_deleted"]
                    else 0
                )
                delta = new_size - old_size
                if quota["storage_used_bytes"] + delta > quota["storage_limit_bytes"]:
                    raise QuotaExceeded

                version = document["current_version"] + 1 if document else 1
                if document:
                    await connection.execute(
                        """UPDATE documents SET filename=$3, content_hash=$4,
                           current_version=$5, size_bytes=$6, allowed_roles=$7,
                           project_id=$8, is_deleted=FALSE, updated_at=now()
                           WHERE tenant_id=$1 AND file_id=$2""",
                        tenant_id,
                        file_id,
                        filename,
                        content_hash,
                        version,
                        new_size,
                        allowed_roles or ["public"],
                        project_id,
                    )
                else:
                    await connection.execute(
                        """INSERT INTO documents
                           (tenant_id, file_id, filename, content_hash, current_version, size_bytes, allowed_roles, project_id)
                           VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
                        tenant_id,
                        file_id,
                        filename,
                        content_hash,
                        version,
                        new_size,
                        allowed_roles or ["public"],
                        project_id,
                    )
                await connection.execute(
                    """INSERT INTO document_versions
                       (tenant_id, file_id, version, filename, content_hash, size_bytes)
                       VALUES ($1, $2, $3, $4, $5, $6)""",
                    tenant_id,
                    file_id,
                    version,
                    filename,
                    content_hash,
                    new_size,
                )
                await connection.execute(
                    """UPDATE tenant_quotas SET storage_used_bytes = storage_used_bytes + $2
                       WHERE tenant_id = $1""",
                    tenant_id,
                    delta,
                )
                if delta:
                    await connection.execute(
                        """INSERT INTO storage_transactions
                           (tenant_id, file_id, version, amount_bytes, kind)
                           VALUES ($1, $2, $3, $4, $5)""",
                        tenant_id,
                        file_id,
                        version,
                        delta,
                        "CHARGE" if delta > 0 else "REFUND",
                    )
                if self._qdrant_store is not None:
                    try:
                        await asyncio.to_thread(
                            self._qdrant_store.index_document,
                            tenant_id=tenant_id,
                            doc_id=file_id,
                            version=version,
                            content_hash=content_hash,
                            content=content,
                            filename=filename,
                            allowed_roles=allowed_roles or ["public"],
                        )
                    except EmbedderUnavailable:
                        raise
                    except ModuleNotFoundError as error:
                        if error.name != "FlagEmbedding":
                            raise
                        raise EmbedderUnavailable("Local embedding model is unavailable") from error
        return {
            "action": "EMBED_REQUIRED",
            "file_id": file_id,
            "version": version,
            "delta_bytes": delta,
            "content_hash": content_hash,
        }

    async def delete_document(self, tenant_id: str, file_id: str) -> dict:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                quota = await connection.fetchrow(
                    "SELECT tenant_id FROM tenant_quotas WHERE tenant_id=$1 FOR UPDATE",
                    tenant_id,
                )
                if quota is None:
                    raise TenantNotFound
                document = await connection.fetchrow(
                    """SELECT current_version FROM documents
                       WHERE tenant_id=$1 AND file_id=$2 FOR UPDATE""",
                    tenant_id,
                    file_id,
                )
                if document is None:
                    raise DocumentNotFound
                deleted = await connection.fetchrow(
                    """UPDATE documents SET is_deleted=TRUE, updated_at=now()
                       WHERE tenant_id=$1 AND file_id=$2 AND is_deleted=FALSE
                       RETURNING size_bytes, current_version""",
                    tenant_id,
                    file_id,
                )
                if deleted is None:
                    return {"deleted": False, "refunded_bytes": 0}
                refund = deleted["size_bytes"]
                await connection.execute(
                    """UPDATE tenant_quotas SET storage_used_bytes =
                       GREATEST(0, storage_used_bytes - $2) WHERE tenant_id=$1""",
                    tenant_id,
                    refund,
                )
                if refund:
                    await connection.execute(
                        """INSERT INTO storage_transactions
                           (tenant_id, file_id, version, amount_bytes, kind)
                           VALUES ($1, $2, $3, $4, 'REFUND')""",
                        tenant_id,
                        file_id,
                        deleted["current_version"],
                        -refund,
                    )
                if self._qdrant_store is not None:
                    await asyncio.to_thread(self._qdrant_store.soft_delete, tenant_id, file_id)
        return {"deleted": True, "refunded_bytes": refund}

    async def get_quota(self, tenant_id: str) -> dict:
        async with self._pool.acquire() as connection:
            quota = await connection.fetchrow(
                """SELECT tenant_id, plan_type, query_limit_monthly,
                          queries_used_month, query_month,
                          date_trunc('month', now())::date AS current_month,
                          storage_limit_bytes, storage_used_bytes
                   FROM tenant_quotas WHERE tenant_id=$1""",
                tenant_id,
            )
            if quota is None:
                raise TenantNotFound
            transactions = await connection.fetch(
                """SELECT amount_bytes, kind FROM storage_transactions
                   WHERE tenant_id=$1 ORDER BY id""",
                tenant_id,
            )
            versions = await connection.fetch(
                """SELECT file_id, version, filename, content_hash, size_bytes
                   FROM document_versions WHERE tenant_id=$1
                   ORDER BY file_id, version""",
                tenant_id,
            )
        used_month = quota["queries_used_month"] if quota["query_month"] == quota["current_month"] else 0
        plan_type = "cloud_saas" if quota["plan_type"] == "cloud" else "on_prem_dgx"
        storage_limit = quota["storage_limit_bytes"]
        storage_used = quota["storage_used_bytes"]
        query_limit = quota["query_limit_monthly"] if plan_type == "cloud_saas" else None
        return {
            **dict(quota),
            "plan_type": plan_type,
            "queries_used_monthly": used_month,
            "query_limit_monthly": query_limit,
            "storage_used_gb": storage_used / (1024 ** 3),
            "storage_limit_gb": storage_limit / (1024 ** 3),
            "transactions": [dict(row) for row in transactions],
            "versions": [dict(row) for row in versions],
        }


def migration_sql() -> str:
    migrations = Path(__file__).resolve().parents[2] / "migrations"
    return "\n".join(
        (migrations / filename).read_text(encoding="utf-8-sig")
        for filename in (
            "001_storage_versioning_quota.sql",
            "002_query_metering_chat_history.sql",
            "003_line_webhook_api_keys.sql",
            "004_frontend_integration_gaps.sql",
            "005_calibrate_abstention_threshold.sql",
            "006_documents_project_id_and_index.sql",
        )
    )
