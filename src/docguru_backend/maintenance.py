"""Operational maintenance operations for PostgreSQL document state and Qdrant."""
from __future__ import annotations

from datetime import timedelta

import asyncpg
from qdrant_client import QdrantClient, models
from docguru_backend.contracts import DENSE_VECTOR_NAME, DENSE_DIMENSIONS, PAYLOAD_INDEX_SPECS, SPARSE_VECTOR_NAME
from docguru_backend.qdrant_store import QdrantStore

DEFAULT_COLLECTION = "docsearch_prod"


async def optimize_qdrant_index(*, qdrant_url: str, collection: str = DEFAULT_COLLECTION,
                                dry_run: bool = True) -> dict:
    """Reassert the optimizer threshold; Qdrant performs optimization asynchronously."""
    client = QdrantClient(url=qdrant_url)
    if not client.collection_exists(collection):
        return {"collection": collection, "optimized": False, "reason": "collection_missing"}
    if not dry_run:
        client.update_collection(collection_name=collection,
                                 optimizers_config=models.OptimizersConfigDiff(indexing_threshold=10000))
    return {"collection": collection, "optimization_requested": not dry_run,
            "status": "preview" if dry_run else "requested"}


async def cleanup_soft_deleted_orphans(*, pool: asyncpg.Pool, qdrant: QdrantClient,
                                       collection: str = DEFAULT_COLLECTION,
                                       retention_days: int = 30, dry_run: bool = True) -> dict:
    if retention_days < 0:
        raise ValueError("retention_days must be non-negative")
    cutoff = timedelta(days=retention_days)
    async with pool.acquire() as conn:
        async with conn.transaction():
            rows = await conn.fetch(
                "SELECT tenant_id, file_id FROM documents "
                "WHERE is_deleted=TRUE AND updated_at <= now() - $1::interval "
                "FOR UPDATE SKIP LOCKED",
                cutoff,
            )
            if dry_run or not rows:
                return {"candidate_documents": len(rows), "delete_requests": 0, "dry_run": dry_run}
            has_collection = qdrant.collection_exists(collection)
            if has_collection:
                qdrant.delete(collection_name=collection, points_selector=models.FilterSelector(
                    filter=models.Filter(should=[
                        QdrantStore.document_filter(row["tenant_id"], row["file_id"]) for row in rows
                    ])
                ), wait=True)
    return {"candidate_documents": len(rows), "delete_requests": len(rows) if has_collection else 0,
            "dry_run": False}


async def run_drift_audit(*, pool: asyncpg.Pool, qdrant: QdrantClient,
                          collection: str = DEFAULT_COLLECTION, dry_run: bool = False) -> dict:
    active = await pool.fetch("SELECT tenant_id, file_id, current_version FROM documents WHERE is_deleted=FALSE")
    expected = {(r["tenant_id"], r["file_id"], r["current_version"]) for r in active}
    found: set[tuple[str, str, int]] = set()
    contract_issues = []
    if qdrant.collection_exists(collection):
        info = qdrant.get_collection(collection)
        vectors = info.config.params.vectors
        sparse_vectors = info.config.params.sparse_vectors or {}
        if not isinstance(vectors, dict) or DENSE_VECTOR_NAME not in vectors:
            contract_issues.append(f"missing_named_vector:{DENSE_VECTOR_NAME}")
        else:
            dense = vectors[DENSE_VECTOR_NAME]
            if dense.size != DENSE_DIMENSIONS:
                contract_issues.append(f"wrong_dense_dimensions:{dense.size}")
            if getattr(dense.distance, "value", dense.distance) != "Cosine":
                contract_issues.append("wrong_dense_distance")
            if dense.on_disk is not True:
                contract_issues.append("dense_vectors_not_on_disk")
            turbo = getattr(getattr(dense.quantization_config, "turbo", None), "bits", None)
            if getattr(turbo, "value", turbo) != "bits4":
                contract_issues.append("wrong_dense_quantization_bits")
            if getattr(getattr(dense.quantization_config, "turbo", None), "always_ram", None) is not True:
                contract_issues.append("dense_quantization_not_always_ram")
        if SPARSE_VECTOR_NAME not in sparse_vectors:
            contract_issues.append(f"missing_sparse_vector:{SPARSE_VECTOR_NAME}")
        elif getattr(getattr(sparse_vectors[SPARSE_VECTOR_NAME], "modifier", None), "value", None) != "idf":
            contract_issues.append("wrong_sparse_modifier")
        hnsw = info.config.hnsw_config
        if hnsw.m != 0 or hnsw.payload_m != 16:
            contract_issues.append("wrong_hnsw_parameters")
        payload_schema = info.payload_schema or {}
        missing_indexes = sorted(spec["field_name"] for spec in PAYLOAD_INDEX_SPECS
                                 if spec["field_name"] not in payload_schema)
        if missing_indexes:
            contract_issues.append("missing_payload_indexes:" + ",".join(missing_indexes))
        offset = None
        while True:
            points, offset = qdrant.scroll(collection_name=collection, offset=offset, limit=256,
                                           scroll_filter=models.Filter(must=[models.FieldCondition(
                                               key="is_latest", match=models.MatchValue(value=True))]),
                                           with_payload=["tenant_id", "doc_id", "version"], with_vectors=False)
            for point in points:
                payload = point.payload or {}
                if payload.get("tenant_id") and payload.get("doc_id") and payload.get("version") is not None:
                    found.add((str(payload["tenant_id"]), str(payload["doc_id"]), int(payload["version"])))
            if offset is None:
                break
    else:
        contract_issues.append("missing_collection:" + collection)
    return {"active_documents": len(expected), "indexed_documents": len(found),
            "missing_in_qdrant": sorted([list(x) for x in expected - found]),
            "orphaned_in_qdrant": sorted([list(x) for x in found - expected]),
            "collection_contract_issues": contract_issues, "dry_run": dry_run}
