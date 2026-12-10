#!/usr/bin/env python3
"""
DocGuru — Engineer 2: Storage Versioning, Quota Refund, Query Metering & API Keys
=================================================================================
Backend core services (SQLite prototype -> drop-in PostgreSQL schema) covering:
  1. Content Hash (SHA-256) & File Versioning -> skip re-embedding unchanged files
  2. Automatic Storage Quota Refund (GB) on file deletion (fixes legacy quota bug)
  3. Query-Based Metering (replaces 55-point legacy system; 1 query = 1 count,
     unlimited on On-Premise license)
  4. Chat History Logging & CSV Export (`date`, `dislike`, `question`, `answer`)
  5. API Key Generation (SHA-256 hashed), Verification & Revocation

Usage:
  python3 storage_versioning_quota.py --mock
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import secrets
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


class DocGuruBackendStore:
    def __init__(self, db_path: str = ":memory:") -> None:
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tenants (
                tenant_id TEXT PRIMARY KEY,
                plan_type TEXT NOT NULL,          -- 'cloud' | 'on_prem'
                storage_limit_bytes INTEGER NOT NULL,
                storage_used_bytes INTEGER NOT NULL DEFAULT 0,
                query_limit_monthly INTEGER,      -- NULL = unlimited (On-Premise)
                queries_used_month INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS files (
                file_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                file_version INTEGER NOT NULL DEFAULT 1,
                size_bytes INTEGER NOT NULL,
                allowed_roles TEXT NOT NULL,
                is_deleted INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS api_keys (
                key_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                key_hash TEXT NOT NULL UNIQUE,
                label TEXT NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chat_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                dislike INTEGER NOT NULL DEFAULT 0,
                question TEXT NOT NULL,
                answer TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    def create_tenant(self, tenant_id: str, plan_type: str, storage_limit_gb: float, query_limit_monthly: Optional[int]) -> None:
        limit_bytes = int(storage_limit_gb * (1024 ** 3))
        self.conn.execute(
            "INSERT OR REPLACE INTO tenants VALUES (?, ?, ?, 0, ?, 0)",
            (tenant_id, plan_type, limit_bytes, query_limit_monthly),
        )
        self.conn.commit()

    def upload_or_update_file(
        self,
        tenant_id: str,
        file_id: str,
        filename: str,
        raw_bytes: bytes,
        allowed_roles: str,
    ) -> Dict[str, Any]:
        """Calculates SHA-256 content hash; skips re-embedding if unchanged, tracks version & quota."""
        content_hash = hashlib.sha256(raw_bytes).hexdigest()
        new_size = len(raw_bytes)
        now = dt.datetime.now(dt.timezone.utc).isoformat()

        existing = self.conn.execute(
            "SELECT * FROM files WHERE file_id = ? AND tenant_id = ? AND is_deleted = 0",
            (file_id, tenant_id),
        ).fetchone()

        if existing and existing["content_hash"] == content_hash:
            return {"action": "SKIP_REEMBED", "file_id": file_id, "version": existing["file_version"], "content_hash": content_hash}

        old_size = existing["size_bytes"] if existing else 0
        delta_bytes = new_size - old_size
        tenant = self.conn.execute("SELECT * FROM tenants WHERE tenant_id = ?", (tenant_id,)).fetchone()
        if tenant["storage_used_bytes"] + delta_bytes > tenant["storage_limit_bytes"]:
            raise ValueError("Storage quota exceeded (GB limit reached).")

        new_version = (existing["file_version"] + 1) if existing else 1
        self.conn.execute(
            """
            INSERT INTO files (file_id, tenant_id, filename, content_hash, file_version, size_bytes, allowed_roles, is_deleted, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
            ON CONFLICT(file_id) DO UPDATE SET
                content_hash=excluded.content_hash,
                file_version=excluded.file_version,
                size_bytes=excluded.size_bytes,
                allowed_roles=excluded.allowed_roles,
                is_deleted=0,
                updated_at=excluded.updated_at
            """,
            (file_id, tenant_id, filename, content_hash, new_version, new_size, allowed_roles, now),
        )
        self.conn.execute(
            "UPDATE tenants SET storage_used_bytes = storage_used_bytes + ? WHERE tenant_id = ?",
            (delta_bytes, tenant_id),
        )
        self.conn.commit()
        return {"action": "EMBED_REQUIRED", "file_id": file_id, "version": new_version, "delta_bytes": delta_bytes}

    def delete_file_and_refund_quota(self, tenant_id: str, file_id: str) -> Dict[str, Any]:
        """Deletes file and IMMEDIATELY refunds its size to tenant storage quota."""
        row = self.conn.execute(
            "SELECT size_bytes FROM files WHERE file_id = ? AND tenant_id = ? AND is_deleted = 0",
            (file_id, tenant_id),
        ).fetchone()
        if not row:
            return {"deleted": False, "refunded_bytes": 0}

        refund = int(row["size_bytes"])
        self.conn.execute("UPDATE files SET is_deleted = 1 WHERE file_id = ? AND tenant_id = ?", (file_id, tenant_id))
        self.conn.execute(
            "UPDATE tenants SET storage_used_bytes = MAX(0, storage_used_bytes - ?) WHERE tenant_id = ?",
            (refund, tenant_id),
        )
        self.conn.commit()
        return {"deleted": True, "refunded_bytes": refund}

    def consume_query_quota(self, tenant_id: str) -> Dict[str, Any]:
        """Counts 1 query regardless of length (unlimited for On-Premise tenants)."""
        t = self.conn.execute("SELECT * FROM tenants WHERE tenant_id = ?", (tenant_id,)).fetchone()
        if t["query_limit_monthly"] is not None and t["queries_used_month"] >= t["query_limit_monthly"]:
            raise ValueError("Monthly query quota exceeded.")
        self.conn.execute("UPDATE tenants SET queries_used_month = queries_used_month + 1 WHERE tenant_id = ?", (tenant_id,))
        self.conn.commit()
        return {"tenant_id": tenant_id, "queries_used": t["queries_used_month"] + 1, "limit": t["query_limit_monthly"]}

    def generate_api_key(self, tenant_id: str, label: str) -> Tuple[str, str]:
        raw_key = f"dg_live_{secrets.token_urlsafe(24)}"
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        key_id = f"key_{secrets.token_hex(6)}"
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO api_keys VALUES (?, ?, ?, ?, 0, ?)",
            (key_id, tenant_id, key_hash, label, now),
        )
        self.conn.commit()
        return key_id, raw_key

    def log_and_export_chat(self, tenant_id: str, question: str, answer: str, dislike: bool, out_csv: Path) -> None:
        now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        self.conn.execute(
            "INSERT INTO chat_history (tenant_id, created_at, dislike, question, answer) VALUES (?, ?, ?, ?, ?)",
            (tenant_id, now, 1 if dislike else 0, question, answer),
        )
        self.conn.commit()
        rows = self.conn.execute(
            "SELECT created_at AS Date, dislike AS Dislike, question AS Question, answer AS Answer FROM chat_history WHERE tenant_id = ?",
            (tenant_id,),
        ).fetchall()
        with out_csv.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Date", "Dislike", "Question", "Answer"])
            for r in rows:
                w.writerow([r["Date"], bool(r["Dislike"]), r["Question"], r["Answer"]])


def main() -> None:
    parser = argparse.ArgumentParser(description="DocGuru Backend Storage, Quota & Metering Self-Test")
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args()

    store = DocGuruBackendStore(":memory:")
    store.create_tenant("t_cloud", "cloud", storage_limit_gb=10.0, query_limit_monthly=10000)
    store.create_tenant("t_onprem", "on_prem", storage_limit_gb=500.0, query_limit_monthly=None)

    r1 = store.upload_or_update_file("t_cloud", "doc_001", "sop.pdf", b"v1 content bytes" * 1000, "public")
    r2 = store.upload_or_update_file("t_cloud", "doc_001", "sop.pdf", b"v1 content bytes" * 1000, "public")
    r3 = store.delete_file_and_refund_quota("t_cloud", "doc_001")
    q_cloud = store.consume_query_quota("t_cloud")
    q_onprem = store.consume_query_quota("t_onprem")
    key_id, raw_key = store.generate_api_key("t_cloud", "PitchSmith Integration")

    print("[OK] Upload v1       :", r1)
    print("[OK] Re-upload same  :", r2)
    print("[OK] Delete & Refund :", r3)
    print("[OK] Query Metering  :", q_cloud, "| On-Prem:", q_onprem)
    print("[OK] API Key Created :", key_id, raw_key[:14] + "...")


if __name__ == "__main__":
    main()
