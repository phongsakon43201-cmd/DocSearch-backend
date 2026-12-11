from __future__ import annotations

import hashlib
import json
import os
from typing import Protocol, runtime_checkable
from urllib.parse import quote
from uuid import UUID

import asyncpg
import httpx


@runtime_checkable
class LineContentFetcher(Protocol):
    async def fetch(self, message_id: str) -> bytes: ...


@runtime_checkable
class ReceiptInspectorAdapter(Protocol):
    async def inspect(
        self, *, tenant_id: str, message_id: str, media_type: str,
        content: bytes, content_hash: str, submitted_by: str | None = None,
    ) -> dict: ...


class HttpxLineContentFetcher:
    """Fetch original media bytes through LINE's Content API."""

    def __init__(self, access_token: str | None = None):
        self._access_token = access_token or os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")

    async def fetch(self, message_id: str) -> bytes:
        if not self._access_token:
            raise RuntimeError("LINE_CHANNEL_ACCESS_TOKEN is unset")
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(
                "https://api-data.line.me/v2/bot/message/"
                f"{quote(message_id, safe='')}/content",
                headers={"Authorization": f"Bearer {self._access_token}"},
            )
            response.raise_for_status()
            return response.content


class StubReceiptInspectorAdapter:
    """No-op inspector seam; OCR and duplicate receipt logic belong elsewhere."""

    async def inspect(
        self, *, tenant_id: str, message_id: str, media_type: str,
        content: bytes, content_hash: str, submitted_by: str | None = None,
    ) -> dict:
        return {
            "status": "INSPECTION_NOT_CONFIGURED", "tenant_id": tenant_id,
            "message_id": message_id, "media_type": media_type,
            "content_hash": content_hash,
            "submitted_by": submitted_by,
        }


class LineWebhookService:
    """Resolve, deduplicate, and asynchronously process LINE media jobs."""

    def __init__(
        self, pool: asyncpg.Pool, content_fetcher: LineContentFetcher,
        receipt_inspector: ReceiptInspectorAdapter,
    ):
        self._pool = pool
        self._content_fetcher = content_fetcher
        self._receipt_inspector = receipt_inspector

    async def enqueue(self, payload: dict) -> list[dict]:
        destination_id = payload.get("destination")
        tenant_id = await self._resolve_tenant(destination_id)
        if tenant_id is None:
            raise ValueError("LINE destination is not mapped to a tenant")
        jobs = []
        for event in payload.get("events", []):
            message = event.get("message") or {}
            if message.get("type") not in {"image", "file"}:
                continue
            event_id, message_id = event.get("webhookEventId"), message.get("id")
            created = True
            async with self._pool.acquire() as connection:
                async with connection.transaction():
                    row = await connection.fetchrow(
                        """INSERT INTO line_webhook_jobs
                           (tenant_id, webhook_event_id, message_id, media_type)
                           VALUES ($1,$2,$3,$4) ON CONFLICT DO NOTHING
                           RETURNING job_id, status""",
                        tenant_id, event_id, message_id, message["type"],
                    )
                    if row is None:
                        created = False
                        row = await connection.fetchrow(
                            """SELECT job_id, status FROM line_webhook_jobs
                               WHERE tenant_id=$3 AND
                                 (($1::text IS NOT NULL AND webhook_event_id=$1)
                                  OR ($2::text IS NOT NULL AND message_id=$2))
                               ORDER BY created_at LIMIT 1""",
                            event_id, message_id, tenant_id,
                        )
            if row is not None:
                jobs.append({
                    "job_id": str(row["job_id"]), "status": row["status"],
                    "created": created,
                    "tenant_id": tenant_id, "message_id": message_id,
                    "media_type": message["type"],
                    "submitted_by": (event.get("source") or {}).get("userId"),
                })
        return jobs

    async def _resolve_tenant(self, destination_id: str | None) -> str | None:
        if destination_id:
            async with self._pool.acquire() as connection:
                tenant_id = await connection.fetchval(
                    "SELECT tenant_id FROM line_channels WHERE destination_id=$1", destination_id
                )
            if tenant_id:
                return tenant_id
        return os.getenv("LINE_DEFAULT_TENANT_ID") or None

    async def process(self, job: dict) -> None:
        try:
            content = await self._content_fetcher.fetch(job["message_id"])
            content_hash = hashlib.sha256(content).hexdigest()
            result = await self._receipt_inspector.inspect(
                tenant_id=job["tenant_id"], message_id=job["message_id"],
                media_type=job["media_type"], content=content, content_hash=content_hash,
                submitted_by=job.get("submitted_by"),
            )
            status, result_json, error_message = "COMPLETED", json.dumps(result), None
        except Exception as error:
            status, result_json, error_message = "FAILED", None, str(error) or type(error).__name__
        async with self._pool.acquire() as connection:
            await connection.execute(
                """UPDATE line_webhook_jobs SET status=$2, result_json=$3::jsonb,
                   error_message=$4, updated_at=now() WHERE job_id=$1""",
                UUID(job["job_id"]), status, result_json, error_message,
            )

    async def get_job(self, tenant_id: str, job_id: str) -> dict | None:
        async with self._pool.acquire() as connection:
            row = await connection.fetchrow(
                """SELECT job_id, tenant_id, webhook_event_id, message_id, media_type,
                          status, result_json, error_message, created_at, updated_at
                   FROM line_webhook_jobs WHERE tenant_id=$1 AND job_id=$2""",
                tenant_id, job_id,
            )
        if row is None:
            return None
        result = dict(row)
        result["job_id"] = str(result["job_id"])
        if isinstance(result["result_json"], str):
            result["result_json"] = json.loads(result["result_json"])
        return result
