from __future__ import annotations

import hashlib
import secrets
from typing import Iterable
from uuid import UUID

import asyncpg


ALLOWED_SCOPES = frozenset({"query", "ingest", "admin"})


class ApiKeyNotFound(Exception):
    pass


class InvalidApiKeyScopes(Exception):
    pass


class ApiKeyService:
    """Own API key creation, lookup, scope checks, and revocation lifecycle."""

    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool

    async def create(self, tenant_id: str, scopes: Iterable[str]) -> dict:
        normalized = sorted(set(scopes))
        if not normalized or not set(normalized) <= ALLOWED_SCOPES:
            raise InvalidApiKeyScopes
        plaintext = "dg_live_" + secrets.token_urlsafe(32)
        key_hash = hashlib.sha256(plaintext.encode("utf-8")).hexdigest()
        key_prefix = plaintext[:14] + "..."
        async with self._pool.acquire() as connection:
            try:
                row = await connection.fetchrow(
                    """INSERT INTO api_keys (tenant_id, key_hash, key_prefix, scopes)
                       SELECT $1, $2, $3, $4 WHERE EXISTS
                           (SELECT 1 FROM tenant_quotas WHERE tenant_id=$1)
                       RETURNING key_id, tenant_id, key_prefix, scopes, created_at,
                                 revoked_at, last_used_at""",
                    tenant_id, key_hash, key_prefix, normalized,
                )
            except asyncpg.UniqueViolationError as error:
                raise RuntimeError("Generated duplicate API key") from error
        if row is None:
            raise ApiKeyNotFound
        return {**dict(row), "key_id": str(row["key_id"]), "api_key": plaintext}

    async def list(self, tenant_id: str) -> list[dict]:
        async with self._pool.acquire() as connection:
            rows = await connection.fetch(
                """SELECT key_id, key_prefix, scopes, created_at, revoked_at, last_used_at
                   FROM api_keys WHERE tenant_id=$1 ORDER BY created_at DESC, key_id""",
                tenant_id,
            )
        return [{**dict(row), "key_id": str(row["key_id"])} for row in rows]

    async def revoke(self, tenant_id: str, key_id: str) -> None:
        parsed_key_id = _parse_key_id(key_id)
        async with self._pool.acquire() as connection:
            row = await connection.fetchrow(
                """UPDATE api_keys SET revoked_at=COALESCE(revoked_at, now())
                   WHERE tenant_id=$1 AND key_id=$2 RETURNING key_id""",
                tenant_id, parsed_key_id,
            )
        if row is None:
            raise ApiKeyNotFound

    async def delete(self, tenant_id: str, key_id: str) -> None:
        parsed_key_id = _parse_key_id(key_id)
        async with self._pool.acquire() as connection:
            row = await connection.fetchrow(
                """DELETE FROM api_keys WHERE tenant_id=$1 AND key_id=$2
                   RETURNING key_id""",
                tenant_id, parsed_key_id,
            )
        if row is None:
            raise ApiKeyNotFound

    async def verify(self, plaintext: str) -> dict | None:
        if not plaintext.startswith("dg_live_"):
            return None
        key_hash = hashlib.sha256(plaintext.encode("utf-8")).hexdigest()
        async with self._pool.acquire() as connection:
            row = await connection.fetchrow(
                """SELECT key_id, tenant_id, scopes, revoked_at,
                          (last_used_at IS NULL OR last_used_at < now() - interval '1 minute') AS needs_touch
                   FROM api_keys WHERE key_hash=$1""",
                key_hash,
            )
            if row is None or row["revoked_at"] is not None:
                return None
            if row["needs_touch"]:
                await connection.execute(
                    """UPDATE api_keys SET last_used_at=now()
                       WHERE key_id=$1 AND revoked_at IS NULL
                         AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')""",
                    row["key_id"],
                )
        return {"key_id": str(row["key_id"]), "tenant_id": row["tenant_id"], "scopes": row["scopes"]}


def _parse_key_id(key_id: str) -> UUID:
    try:
        return UUID(key_id)
    except ValueError as error:
        raise ApiKeyNotFound from error
