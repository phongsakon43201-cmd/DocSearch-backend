"""นำเอกสารเข้าระบบ: คัดซ้ำด้วย hash, เก็บ version, แกะ -> index พร้อมสิทธิ์ และทำเป็นงานเบื้องหลัง"""
from __future__ import annotations

import hashlib
import shutil
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import index, parsing, tables
from .config import settings

# งานหนัก (OCR/embedding) ทำทีละไฟล์ เพื่อไม่ให้แรม/CPU ล้น
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ingest")
JOBS: dict[str, dict] = {}


def _init(con) -> None:
    con.execute("""CREATE TABLE IF NOT EXISTS documents (
        doc_id VARCHAR PRIMARY KEY, source VARCHAR, sha256 VARCHAR, version INTEGER, groups VARCHAR,
        route VARCHAR, pages INTEGER, n_chunks INTEGER, status VARCHAR, error VARCHAR,
        parse_sec DOUBLE, updated_at TIMESTAMP)""")


def _q(sql: str, params=None, fetch: bool = True):
    with tables._lock, tables._conn() as con:
        _init(con)
        cur = con.execute(sql, params or [])
        return cur.fetchall() if fetch else None


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def list_documents() -> list[dict]:
    cols = ["doc_id", "source", "sha256", "version", "groups", "route", "pages", "n_chunks", "status", "error",
            "parse_sec", "updated_at"]
    return [dict(zip(cols, r)) for r in _q(f"SELECT {', '.join(cols)} FROM documents ORDER BY updated_at DESC")]


def delete_document(doc_id: str) -> bool:
    if not _q("SELECT 1 FROM documents WHERE doc_id = ?", [doc_id]):
        return False
    index.delete_doc(doc_id)
    tables.drop_for_doc(doc_id)
    _q("DELETE FROM documents WHERE doc_id = ?", [doc_id], fetch=False)
    return True


def _process(job_id: str, saved: Path, source: str, groups: list[str]) -> None:
    job = JOBS[job_id]
    job["status"] = "running"
    digest = sha256_of(saved)
    try:
        same = _q("SELECT doc_id, groups FROM documents WHERE sha256 = ? AND status = 'ready'", [digest])
        if same and set(same[0][1].split(",")) == set(groups):
            job.update(status="skipped", doc_id=same[0][0], detail="ไฟล์นี้เคยนำเข้าแล้ว (hash เดียวกัน) ไม่ embed ซ้ำ")
            return
        prev = _q("SELECT doc_id, version FROM documents WHERE source = ?", [source])
        doc_id, version = (prev[0][0], prev[0][1] + 1) if prev else (uuid.uuid4().hex[:12], 1)
        job.update(doc_id=doc_id, version=version)
        _q("INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?, ?, ?, 0, 0, 'processing', NULL, 0, ?)",
           [doc_id, source, digest, version, ",".join(groups), "", datetime.now()], fetch=False)

        t0 = time.perf_counter()
        tables.drop_for_doc(doc_id)
        parsed = parsing.parse(saved, doc_id)
        parse_sec = time.perf_counter() - t0
        (settings.parsed_dir / f"{doc_id}.md").write_text(parsed.markdown, encoding="utf-8")
        if parsed.tables:
            tables.register(parsed.tables, doc_id, source, groups)
        n = index.index_doc(doc_id, source, version, groups, parsed.markdown, content_hash=digest)
        _q("UPDATE documents SET route=?, pages=?, n_chunks=?, status='ready', error=NULL, parse_sec=?, updated_at=? "
           "WHERE doc_id=?", [parsed.route, parsed.pages, n, round(parse_sec, 2), datetime.now(), doc_id], fetch=False)
        job.update(status="ready", route=parsed.route, chunks=n, tables=parsed.tables,
                   seconds=round(time.perf_counter() - t0, 1))
    except Exception as e:  # เก็บข้อผิดพลาดไว้ให้ดูผ่าน API
        job.update(status="error", detail=f"{type(e).__name__}: {e}", trace=traceback.format_exc()[-1500:])
        if job.get("doc_id"):
            _q("UPDATE documents SET status='error', error=? WHERE doc_id=?", [str(e)[:500], job["doc_id"]], fetch=False)


def submit(upload_path: Path, filename: str, groups: list[str]) -> str:
    """บันทึกไฟล์ลง data/files แล้วส่งเข้าคิว คืน job_id"""
    if Path(filename).suffix.lower() not in parsing.SUPPORTED:
        raise ValueError(f"ไม่รองรับไฟล์ {Path(filename).suffix}")
    job_id = uuid.uuid4().hex[:12]
    saved = settings.files_dir / f"{job_id}_{Path(filename).name}"
    shutil.copyfile(upload_path, saved)
    JOBS[job_id] = {"job_id": job_id, "source": filename, "groups": groups, "status": "queued"}
    _pool.submit(_process, job_id, saved, filename, groups)
    return job_id


def ingest_now(path: Path, groups: list[str]) -> dict:
    """นำเข้าแบบรอผล (ใช้ในสคริปต์/ทดสอบ)"""
    job_id = submit(path, path.name, groups)
    while JOBS[job_id]["status"] in ("queued", "running"):
        time.sleep(0.2)
    return JOBS[job_id]
