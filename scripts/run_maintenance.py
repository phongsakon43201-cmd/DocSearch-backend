#!/usr/bin/env python3
"""Run DocGuru's scheduled index and document maintenance jobs."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shlex
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import asyncpg
from qdrant_client import QdrantClient
from docguru_backend.maintenance import (cleanup_soft_deleted_orphans, optimize_qdrant_index,
                                          run_drift_audit)


def load_bundle_environment() -> None:
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
            if match and match.group(1) not in os.environ:
                values = shlex.split(match.group(2), comments=False, posix=True)
                os.environ[match.group(1)] = values[0] if values else ""
    if not os.getenv("DATABASE_URL"):
        user = quote(os.getenv("POSTGRES_USER", "docguru"), safe="")
        password = quote(os.getenv("POSTGRES_PASSWORD", ""), safe="")
        database = quote(os.getenv("POSTGRES_DB", "docguru"), safe="")
        os.environ["DATABASE_URL"] = f"postgresql://{user}:{password}@localhost:5432/{database}"


async def run(job: str, dry_run: bool) -> dict:
    load_bundle_environment()
    dsn = os.getenv("DATABASE_URL", "postgresql://docguru:docguru_local@localhost:5432/docguru")
    qdrant_url = os.getenv("QDRANT_URL", "http://localhost:6333")
    collection = os.getenv("QDRANT_COLLECTION", "docsearch_prod")
    pool = await asyncpg.create_pool(dsn)
    qdrant = QdrantClient(url=qdrant_url)
    try:
        results = {}
        if job in {"all", "optimize"}:
            results["optimize"] = await optimize_qdrant_index(qdrant_url=qdrant_url,
                                                               collection=collection, dry_run=dry_run)
        if job in {"all", "cleanup"}:
            results["cleanup"] = await cleanup_soft_deleted_orphans(pool=pool, qdrant=qdrant,
                                                                     collection=collection, dry_run=dry_run)
        if job in {"all", "drift-audit"}:
            results["drift_audit"] = await run_drift_audit(pool=pool, qdrant=qdrant,
                                                            collection=collection, dry_run=dry_run)
        return results
    finally:
        await pool.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", choices=("all", "optimize", "cleanup", "drift-audit"), default="all")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", dest="dry_run", action="store_true")
    modes.add_argument("--apply", dest="dry_run", action="store_false",
                       help="apply optimizer settings and cleanup changes")
    parser.set_defaults(dry_run=True)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args.job, args.dry_run)), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
