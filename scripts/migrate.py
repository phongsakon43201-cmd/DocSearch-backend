#!/usr/bin/env python3
"""Apply numbered SQL migrations once, recording each successful version."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import asyncpg


MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


async def migrate() -> None:
    database_url = os.environ["DATABASE_URL"]
    connection = await asyncpg.connect(database_url, timeout=10)
    try:
        async with connection.transaction():
            await connection.execute("SELECT pg_advisory_xact_lock(hashtext('docguru:migrations'))")
            await connection.execute(
                """CREATE TABLE IF NOT EXISTS docguru_schema_migrations (
                       version TEXT PRIMARY KEY,
                       applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                   )"""
            )
            for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
                applied = await connection.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM docguru_schema_migrations WHERE version=$1)",
                    path.name,
                )
                if applied:
                    continue
                await connection.execute(path.read_text(encoding="utf-8-sig"))
                await connection.execute(
                    "INSERT INTO docguru_schema_migrations(version) VALUES($1)", path.name
                )
                print(f"Applied migration {path.name}", flush=True)
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(migrate())
