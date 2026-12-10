#!/usr/bin/env python3
"""
DocSearch / DocGuru — Engineer 2: Qdrant v1.19+ Full Production Config & RBAC Runner
====================================================================================
Implements the complete Qdrant v1.19+ spec for `docsearch_prod`:
  1. init_collection()              : Named vectors (dense + sparse BM25 IDF), TQ4 Pinned
                                      or Turbo4 Disk, and all 10 Payload Indexes (incl.
                                      `is_latest`, `file_path` prefix=True, `pageindex_doc_id`)
  2. is_unchanged() &
     deprecate_old_versions()       : Content hash check + auto-mark old chunks `is_latest=False`
  3. search_with_rbac()             : `/points/query` with hard filter (`tenant_id`,
                                      `is_latest=True`, `allowed_roles`, optional `file_path`)
  4. hybrid_search_rrf()            : Prefetch Dense (TQ4 + Rescore) + Sparse (Per-Tenant IDF)
                                      fused via RRF under strict RBAC
  5. HybridQdrantPageIndexRunner    : Uses Qdrant Hybrid RRF + RBAC to select authorized
                                      `pageindex_doc_id`s (`select_document_scope`) before
                                      passing to PageIndex for Phase 1 long-doc comparison
  6. X-Qdrant-Route-Affinity Header : Routes by `user_id` / `session_id` across replicas

Usage:
  python3 qdrant_v119_config.py --mock
"""

from __future__ import annotations

import argparse
import json
from typing import Any, Callable, Dict, List, Optional


DEFAULT_COLLECTION = "docsearch_prod"


def build_v119_collection_config(dense_dims: int = 1024, mode: str = "tq4_pinned") -> Dict[str, Any]:
    """Builds Qdrant v1.19+ collection schema for `docsearch_prod`."""
    if mode == "tq4_pinned":
        dense_cfg: Dict[str, Any] = {
            "size": dense_dims,
            "distance": "Cosine",
            "on_disk": True,       # memory="cold" (originals on NVMe disk)
        }
        quant_cfg: Optional[Dict[str, Any]] = {
            "turbo": {
                "bits": "bits4",
                "always_ram": True,  # memory="pinned" (quantized vectors pinned in RAM)
            }
        }
    elif mode == "turbo4_disk":
        dense_cfg = {
            "size": dense_dims,
            "distance": "Cosine",
            "datatype": "turbo4",  # Up to 9x disk reduction (no float32 originals/rescoring)
            "on_disk": False,
        }
        quant_cfg = None
    else:
        raise ValueError(f"Unsupported mode: {mode}")

    body: Dict[str, Any] = {
        "vectors": {"dense": dense_cfg},
        "sparse_vectors": {
            "bm25": {"modifier": "idf"},  # Language-Neutral BM25 + Per-Tenant IDF
        },
        "hnsw_config": {
            "payload_m": 16,
            "m": 0,  # Per-tenant isolated HNSW subgraphs via tenant_id is_tenant=True
        },
    }
    if quant_cfg is not None:
        body["quantization_config"] = quant_cfg
    return body


def build_payload_index_schemas() -> List[Dict[str, Any]]:
    """All 10 Payload Indexes matching the Engineer 2 DocSearch v1.19+ specification."""
    return [
        {"field_name": "tenant_id", "field_schema": {"type": "keyword", "is_tenant": True}},
        {"field_name": "doc_id", "field_schema": "keyword"},
        {"field_name": "content_hash", "field_schema": "keyword"},
        {"field_name": "version", "field_schema": "integer"},
        {"field_name": "is_latest", "field_schema": "bool"},
        {"field_name": "allowed_roles", "field_schema": "keyword"},
        {"field_name": "file_path", "field_schema": {"type": "keyword", "prefix": True}},
        {"field_name": "page_number", "field_schema": "integer"},
        {
            "field_name": "chunk_text",
            "field_schema": {
                "type": "text",
                "tokenizer": "whitespace",  # Language-neutral (disables English stemmer for Thai)
                "lowercase": True,
            },
        },
        {"field_name": "pageindex_doc_id", "field_schema": "keyword"},
    ]


def build_affinity_headers(session_or_user_id: str, api_key: str = "") -> Dict[str, str]:
    """Replica Read Affinity header keyed by `user_id` / `session_id`."""
    headers = {
        "Content-Type": "application/json",
        "X-Qdrant-Route-Affinity": session_or_user_id,
    }
    if api_key:
        headers["api-key"] = api_key
    return headers


def build_rbac_filter(
    tenant_id: str,
    user_roles: List[str],
    file_path_prefix: Optional[str] = None,
) -> Dict[str, Any]:
    """Mandatory database-level filter: tenant isolation + latest version + allowed_roles."""
    effective_roles = list(dict.fromkeys(["public", *user_roles]))
    must: List[Dict[str, Any]] = [
        {"key": "tenant_id", "match": {"value": tenant_id}},
        {"key": "is_latest", "match": {"value": True}},
        {"key": "allowed_roles", "match": {"any": effective_roles}},
    ]
    if file_path_prefix:
        must.append({"key": "file_path", "match": {"prefix": file_path_prefix}})
    return {"must": must}


def init_collection(
    qdrant_url: str,
    collection: str = DEFAULT_COLLECTION,
    dense_dims: int = 1024,
    mode: str = "tq4_pinned",
    api_key: str = "",
) -> None:
    """1. Creates `docsearch_prod` with named vectors, quantization, and all 10 payload indexes."""
    import httpx

    base = qdrant_url.rstrip("/")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["api-key"] = api_key

    r = httpx.put(
        f"{base}/collections/{collection}",
        headers=headers,
        json=build_v119_collection_config(dense_dims, mode),
        timeout=30.0,
    )
    r.raise_for_status()

    for idx_spec in build_payload_index_schemas():
        ir = httpx.put(
            f"{base}/collections/{collection}/index?wait=true",
            headers=headers,
            json=idx_spec,
            timeout=30.0,
        )
        ir.raise_for_status()


def is_unchanged(
    qdrant_url: str,
    tenant_id: str,
    doc_id: str,
    content_hash: str,
    collection: str = DEFAULT_COLLECTION,
    api_key: str = "",
) -> bool:
    """2a. Returns True if an active (`is_latest=True`) chunk already exists with the same SHA-256 hash."""
    import httpx

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["api-key"] = api_key

    body = {
        "filter": {
            "must": [
                {"key": "tenant_id", "match": {"value": tenant_id}},
                {"key": "doc_id", "match": {"value": doc_id}},
                {"key": "content_hash", "match": {"value": content_hash}},
                {"key": "is_latest", "match": {"value": True}},
            ]
        },
        "exact": True,
    }
    resp = httpx.post(f"{qdrant_url.rstrip('/')}/collections/{collection}/points/count", headers=headers, json=body, timeout=15.0)
    resp.raise_for_status()
    return int(resp.json().get("result", {}).get("count", 0)) > 0


def deprecate_old_versions(
    qdrant_url: str,
    tenant_id: str,
    doc_id: str,
    collection: str = DEFAULT_COLLECTION,
    api_key: str = "",
) -> Dict[str, Any]:
    """2b. Marks all existing chunks of `(tenant_id, doc_id)` as `is_latest=False` before upserting new version."""
    import httpx

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["api-key"] = api_key

    body = {
        "payload": {"is_latest": False},
        "filter": {
            "must": [
                {"key": "tenant_id", "match": {"value": tenant_id}},
                {"key": "doc_id", "match": {"value": doc_id}},
                {"key": "is_latest", "match": {"value": True}},
            ]
        },
    }
    resp = httpx.post(
        f"{qdrant_url.rstrip('/')}/collections/{collection}/points/payload?wait=true",
        headers=headers,
        json=body,
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def build_search_with_rbac_payload(
    tenant_id: str,
    user_roles: List[str],
    dense_vector: List[float],
    limit: int = 10,
    oversampling: float = 2.0,
    rescore: bool = True,
    file_path_prefix: Optional[str] = None,
) -> Dict[str, Any]:
    """3. Dense search via `/points/query` with mandatory RBAC + `is_latest=True` + rescoring."""
    return {
        "query": dense_vector,
        "using": "dense",
        "limit": limit,
        "with_payload": True,
        "filter": build_rbac_filter(tenant_id, user_roles, file_path_prefix),
        "params": {
            "quantization": {
                "ignore": False,
                "rescore": rescore,
                "oversampling": oversampling,
            }
        },
    }


def build_hybrid_search_rrf_payload(
    tenant_id: str,
    user_roles: List[str],
    dense_vector: List[float],
    sparse_indices: List[int],
    sparse_values: List[float],
    limit: int = 10,
    oversampling: float = 2.0,
    rescore: bool = True,
    file_path_prefix: Optional[str] = None,
) -> Dict[str, Any]:
    """4. Hybrid RRF search (Dense TQ4 + Sparse Per-Tenant IDF) under strict RBAC + `is_latest=True`."""
    rbac_filter = build_rbac_filter(tenant_id, user_roles, file_path_prefix)
    return {
        "prefetch": [
            {
                "query": dense_vector,
                "using": "dense",
                "limit": limit * 3,
                "filter": rbac_filter,
                "params": {
                    "quantization": {
                        "ignore": False,
                        "rescore": rescore,
                        "oversampling": oversampling,
                    }
                },
            },
            {
                "query": {"indices": sparse_indices, "values": sparse_values},
                "using": "bm25",
                "limit": limit * 3,
                "filter": rbac_filter,
            },
        ],
        "query": {"fusion": "rrf"},
        "limit": limit,
        "with_payload": True,
    }


class HybridQdrantPageIndexRunner:
    """
    5. Phase 1 Hybrid Protocol: Uses Qdrant Hybrid RRF + RBAC to narrow down
    authorized `pageindex_doc_id`s before invoking PageIndex tree search.
    """

    def __init__(
        self,
        qdrant_search_fn: Callable[[Dict[str, Any]], List[Dict[str, Any]]],
        pageindex_query_fn: Callable[[str, List[str]], Dict[str, Any]],
    ) -> None:
        self.qdrant_search_fn = qdrant_search_fn
        self.pageindex_query_fn = pageindex_query_fn

    def select_document_scope(
        self,
        tenant_id: str,
        user_roles: List[str],
        dense_vector: List[float],
        sparse_indices: List[int],
        sparse_values: List[float],
        max_docs: int = 3,
    ) -> List[str]:
        payload = build_hybrid_search_rrf_payload(
            tenant_id, user_roles, dense_vector, sparse_indices, sparse_values, limit=max_docs * 5
        )
        points = self.qdrant_search_fn(payload)
        scoped_ids: List[str] = []
        for pt in points:
            pi_id = pt.get("payload", {}).get("pageindex_doc_id")
            if pi_id and pi_id not in scoped_ids:
                scoped_ids.append(str(pi_id))
            if len(scoped_ids) >= max_docs:
                break
        return scoped_ids

    def run(
        self,
        query_text: str,
        tenant_id: str,
        user_roles: List[str],
        dense_vector: List[float],
        sparse_indices: List[int],
        sparse_values: List[float],
        max_docs: int = 3,
    ) -> Dict[str, Any]:
        doc_scope = self.select_document_scope(
            tenant_id, user_roles, dense_vector, sparse_indices, sparse_values, max_docs=max_docs
        )
        if not doc_scope:
            return {"status": "NO_AUTHORIZED_DOCS", "scoped_pageindex_ids": [], "answer": "ไม่พบเอกสารที่คุณมีสิทธิ์เข้าถึง"}
        result = self.pageindex_query_fn(query_text, doc_scope)
        return {"status": "OK", "scoped_pageindex_ids": doc_scope, "pageindex_result": result}


def main() -> None:
    parser = argparse.ArgumentParser(description="DocSearch Qdrant v1.19+ Production Config & Runner")
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--qdrant-url", type=str, default="http://localhost:6333")
    parser.add_argument("--collection", type=str, default=DEFAULT_COLLECTION)
    parser.add_argument("--mode", choices=["tq4_pinned", "turbo4_disk"], default="tq4_pinned")
    args = parser.parse_args()

    if args.mock:
        indexes = build_payload_index_schemas()
        dense_q = build_search_with_rbac_payload("t_01", ["employee"], [0.1, 0.2], file_path_prefix="/hr/public/")
        hdrs = build_affinity_headers("user_8821_sess_04")

        # Mock HybridQdrantPageIndexRunner
        runner = HybridQdrantPageIndexRunner(
            qdrant_search_fn=lambda _p: [
                {"payload": {"doc_id": "doc_037", "pageindex_doc_id": "pi_56_1_2568"}},
                {"payload": {"doc_id": "doc_038", "pageindex_doc_id": "pi_bot_2568"}},
            ],
            pageindex_query_fn=lambda q, ids: {"queried_ids": ids, "summary": f"Tree search OK for '{q}'"},
        )
        pi_res = runner.run("สรุปความเสี่ยงหมวด 2", "t_01", ["employee"], [0.1, 0.2], [5, 19], [1.2, 0.8])

        print("[OK] 10 Payload Indexes   :", [i["field_name"] for i in indexes])
        print("[OK] RBAC + Prefix Filter :", json.dumps(dense_q["filter"]))
        print("[OK] Affinity Header      :", hdrs)
        print("[OK] PageIndex Hybrid Run :", json.dumps(pi_res, ensure_ascii=False))
    else:
        init_collection(args.qdrant_url, args.collection, mode=args.mode)
        print(f"[OK] Initialized Qdrant v1.19+ collection `{args.collection}` ({args.mode})")


if __name__ == "__main__":
    main()
