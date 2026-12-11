from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from qdrant_client import QdrantClient, models

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def test_packager_dry_run_creates_verifiable_bundle(tmp_path: Path):
    output = tmp_path / "bundle"
    model_dir = tmp_path / "offline-model"
    model_dir.mkdir()
    (model_dir / "weights.bin").write_bytes(b"model")
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/airgap_packager.py"), "--output", str(output),
         "--version", "test", "--model", str(model_dir), "--dry-run"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    bundle = output / "docguru-dgx-bundle-test"
    assert (bundle / "images").is_dir()
    assert (bundle / "models/offline-model/weights.bin").read_bytes() == b"model"
    assert (bundle / "Caddyfile").is_file()
    assert (bundle / "scripts/caddy-entrypoint.sh").is_file()
    manifest = bundle / "bundle_manifest.json"
    original_manifest = manifest.read_bytes()
    data = json.loads(original_manifest)
    assert data['version'] == 'test'
    assert "caddy:2-alpine" in data["images"]
    assert "docguru-backend:0.1.0" in data["images"]
    assert all("paddleocr-genai-vllm-server" not in image for image in data["images"])
    assert data["optional_images"] == [{
        "service": "paddleocr-vl-server",
        "image": "ccr-2vdh3abv-pub.cnc.bj.baidubce.com/paddlepaddle/paddleocr-genai-vllm-server:latest-nvidia-gpu-sm120-offline",
        "included": False,
        "architecture": "linux/arm64 required",
    }]
    included_result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/airgap_packager.py"), "--output", str(tmp_path / "with-paddle"),
         "--version", "test", "--model", str(model_dir), "--dry-run", "--include-paddleocr-vl"],
        capture_output=True, text=True,
    )
    assert included_result.returncode == 0, included_result.stderr
    included_manifest = json.loads(
        (tmp_path / "with-paddle/docguru-dgx-bundle-test/bundle_manifest.json").read_text(encoding="utf-8")
    )
    assert included_manifest["optional_images"][0]["included"] is True
    assert any("paddleocr-genai-vllm-server" in image for image in included_manifest["images"])
    verify = subprocess.run([sys.executable, str(ROOT / "scripts/airgap_packager.py"),
                             "--verify", str(bundle)], capture_output=True, text=True)
    assert verify.returncode == 0, verify.stderr
    sums = bundle / "SHA256SUMS"
    original_sums = sums.read_bytes()
    sums.write_text("a" * 64 + "  ../outside\n", encoding="utf-8")
    verify = subprocess.run([sys.executable, str(ROOT / "scripts/airgap_packager.py"),
                             "--verify", str(bundle)], capture_output=True, text=True)
    assert verify.returncode != 0
    sums.write_bytes(original_sums)
    manifest.write_text("{}", encoding="utf-8")
    verify = subprocess.run([sys.executable, str(ROOT / "scripts/airgap_packager.py"),
                             "--verify", str(bundle)], capture_output=True, text=True)
    assert verify.returncode != 0
    manifest.write_bytes(original_manifest)
    nested_sums = bundle / "models/offline-model/SHA256SUMS"
    nested_sums.write_text("nested payload", encoding="utf-8")
    verify = subprocess.run([sys.executable, str(ROOT / "scripts/airgap_packager.py"),
                             "--verify", str(bundle)], capture_output=True, text=True)
    assert verify.returncode != 0
    nested_sums.unlink()
    (bundle / "models/offline-model/weights.bin").write_bytes(b"tampered")
    verify = subprocess.run([sys.executable, str(ROOT / "scripts/airgap_packager.py"),
                             "--verify", str(bundle)], capture_output=True, text=True)
    assert verify.returncode != 0


@pytest.mark.asyncio
async def test_live_maintenance_dry_run_and_cleanup_with_postgres17_qdrant1203():
    from docguru_backend.maintenance import (cleanup_soft_deleted_orphans, optimize_qdrant_index,
                                              run_drift_audit)
    from docguru_backend.storage_service import migration_sql

    dsn = os.getenv("DATABASE_URL", "postgresql://docguru:docguru_local@localhost:5432/docguru")
    qdrant_url = os.getenv("QDRANT_URL", "http://localhost:6333")
    pool = await asyncpg.create_pool(dsn)
    client = QdrantClient(url=qdrant_url)
    collection = "week8-maintenance-test"
    try:
        assert (await pool.fetchval("SHOW server_version")).startswith("17.")
        assert httpx.get(qdrant_url, timeout=3).json()["version"] == "1.20.3"
        await pool.execute(migration_sql())
        await pool.execute("INSERT INTO tenant_quotas(tenant_id,storage_limit_bytes) VALUES('week8-maint',100) ON CONFLICT DO NOTHING")
        await pool.execute("""INSERT INTO documents
            (tenant_id,file_id,filename,content_hash,current_version,size_bytes,is_deleted,updated_at)
            VALUES('week8-maint','old','old.txt',$1,1,0,TRUE,now()-interval '31 days')
            ON CONFLICT(tenant_id,file_id) DO UPDATE SET is_deleted=TRUE,updated_at=excluded.updated_at""",
            hashlib.sha256(b'old').hexdigest())
        await pool.execute("""INSERT INTO document_versions(tenant_id,file_id,version,filename,content_hash,size_bytes)
            VALUES('week8-maint','old',1,'old.txt',$1,0) ON CONFLICT DO NOTHING""",
            hashlib.sha256(b'old').hexdigest())
        await pool.execute("""INSERT INTO documents
            (tenant_id,file_id,filename,content_hash,current_version,size_bytes,is_deleted,updated_at)
            VALUES('week8-maint','stale','stale.txt',$1,2,0,FALSE,now())
            ON CONFLICT(tenant_id,file_id) DO UPDATE SET current_version=2,is_deleted=FALSE,updated_at=now()""",
            hashlib.sha256(b'stale').hexdigest())
        await pool.execute("""INSERT INTO storage_transactions(tenant_id,file_id,version,amount_bytes,kind)
            VALUES('week8-maint','old',1,1,'CHARGE')""")
        if client.collection_exists(collection):
            client.delete_collection(collection)
        client.create_collection(collection, vectors_config=models.VectorParams(size=1,distance=models.Distance.DOT))
        point_id = str(uuid4())
        client.upsert(collection, points=[models.PointStruct(
            id=point_id, vector=[1.0], payload={"tenant_id": "week8-maint", "doc_id": "old", "version": 1, "is_latest": True}
        )], wait=True)
        client.upsert(collection, points=[models.PointStruct(
            id=str(uuid4()), vector=[1.0], payload={"tenant_id": "week8-maint", "doc_id": "stale", "version": 1, "is_latest": True}
        )], wait=True)
        client.upsert(collection, points=[models.PointStruct(
            id=str(uuid4()), vector=[1.0], payload={"tenant_id": "week8-maint", "doc_id": "prior", "version": 1, "is_latest": False}
        )], wait=True)
        await cleanup_soft_deleted_orphans(pool=pool, qdrant=client, collection=collection, dry_run=True)
        assert client.count(collection, exact=True).count == 3
        assert await pool.fetchval("SELECT count(*) FROM documents WHERE tenant_id='week8-maint' AND file_id='old'") == 1
        optimized = await optimize_qdrant_index(qdrant_url=qdrant_url, collection=collection, dry_run=True)
        assert optimized["status"] == "preview"
        assert (await optimize_qdrant_index(qdrant_url=qdrant_url, collection=collection))["status"] == "preview"
        applied = await optimize_qdrant_index(qdrant_url=qdrant_url, collection=collection, dry_run=False)
        assert applied["optimization_requested"] is True
        audit = await run_drift_audit(pool=pool, qdrant=client, collection=collection, dry_run=True)
        assert audit["missing_in_qdrant"] == [["week8-maint", "stale", 2]]
        assert audit["orphaned_in_qdrant"] == [["week8-maint", "old", 1], ["week8-maint", "stale", 1]]
        cleaned = await cleanup_soft_deleted_orphans(pool=pool, qdrant=client, collection=collection, dry_run=False)
        assert cleaned['delete_requests'] == 1
        assert await pool.fetchval("SELECT count(*) FROM documents WHERE tenant_id='week8-maint' AND file_id='old'") == 1
        assert await pool.fetchval("SELECT count(*) FROM document_versions WHERE tenant_id='week8-maint' AND file_id='old'") == 1
        assert await pool.fetchval("SELECT count(*) FROM storage_transactions WHERE tenant_id='week8-maint' AND file_id='old'") == 1
        assert client.count(collection, exact=True).count == 2
    finally:
        if client.collection_exists(collection):
            client.delete_collection(collection)
        await pool.execute("DELETE FROM storage_transactions WHERE tenant_id='week8-maint'")
        await pool.execute("DELETE FROM document_versions WHERE tenant_id='week8-maint'")
        await pool.execute("DELETE FROM documents WHERE tenant_id='week8-maint'")
        await pool.execute("DELETE FROM tenant_quotas WHERE tenant_id='week8-maint'")
        await pool.close()
