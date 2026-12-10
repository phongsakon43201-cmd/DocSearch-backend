from __future__ import annotations

import hashlib
import re
import uuid
from collections import Counter
from typing import Callable, Sequence

from qdrant_client import QdrantClient, models


DEFAULT_COLLECTION = "docsearch_prod"
_POINT_NAMESPACE = uuid.UUID("b118b663-c564-4d1e-ae07-486723e0e756")


def _word_id(word: str) -> int:
    return int.from_bytes(hashlib.sha1(word.encode("utf-8")).digest()[:4], "big")


class QdrantStore:
    """Own collection setup, idempotent chunk indexing, and authorized search."""

    def __init__(
        self,
        url: str,
        *,
        collection: str = DEFAULT_COLLECTION,
        dense_size: int = 1024,
        api_key: str | None = None,
        embedder: Callable[[str], Sequence[float]] | None = None,
        client: QdrantClient | None = None,
    ) -> None:
        self.collection = collection
        self.dense_size = dense_size
        self.embedder = embedder
        self.client = client or QdrantClient(url=url, api_key=api_key)

    def initialize(self) -> None:
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                collection_name=self.collection,
                vectors_config={
                    "dense": models.VectorParams(
                        size=self.dense_size,
                        distance=models.Distance.COSINE,
                        on_disk=True,
                        quantization_config=models.TurboQuantization(
                            turbo=models.TurboQuantQuantizationConfig(
                                bits=models.TurboQuantBitSize.BITS4,
                                always_ram=True,
                            )
                        ),
                    )
                },
                sparse_vectors_config={
                    "bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)
                },
                hnsw_config=models.HnswConfigDiff(payload_m=16, m=0),
            )

        keyword = models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD)
        indexes = (
            ("tenant_id", models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=True)),
            ("doc_id", keyword),
            ("content_hash", keyword),
            ("version", models.IntegerIndexParams(type=models.IntegerIndexType.INTEGER)),
            ("is_latest", models.BoolIndexParams(type=models.BoolIndexType.BOOL)),
            ("allowed_roles", keyword),
            ("file_path", models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, prefix=True)),
            ("page_number", models.IntegerIndexParams(type=models.IntegerIndexType.INTEGER)),
            (
                "chunk_text",
                models.TextIndexParams(
                    type=models.TextIndexType.TEXT,
                    tokenizer=models.TokenizerType.WHITESPACE,
                    lowercase=True,
                ),
            ),
            ("pageindex_doc_id", keyword),
        )
        existing = self.client.get_collection(self.collection).payload_schema or {}
        for field_name, field_schema in indexes:
            if field_name not in existing:
                self.client.create_payload_index(
                    self.collection,
                    field_name=field_name,
                    field_schema=field_schema,
                    wait=True,
                )

    @staticmethod
    def document_filter(tenant_id: str, doc_id: str) -> models.Filter:
        return models.Filter(
            must=[
                models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant_id)),
                models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id)),
            ]
        )

    def is_unchanged(self, tenant_id: str, doc_id: str, content_hash: str) -> bool:
        result = self.client.count(
            self.collection,
            count_filter=models.Filter(
                must=[
                    models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant_id)),
                    models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id)),
                    models.FieldCondition(key="content_hash", match=models.MatchValue(value=content_hash)),
                    models.FieldCondition(key="is_latest", match=models.MatchValue(value=True)),
                ]
            ),
            exact=True,
        )
        return result.count > 0

    def index_document(
        self,
        *,
        tenant_id: str,
        doc_id: str,
        version: int,
        content_hash: str,
        content: bytes,
        filename: str,
        allowed_roles: Sequence[str] = ("public",),
    ) -> bool:
        if self.is_unchanged(tenant_id, doc_id, content_hash):
            self._deprecate_prior_versions(tenant_id, doc_id, version)
            return False
        if self.embedder is None:
            raise RuntimeError("QdrantStore requires an embedder to index document content")

        text = content.decode("utf-8", errors="replace").strip()
        if not text:
            text = " "
        dense_vector = list(self.embedder(text))
        if len(dense_vector) != self.dense_size:
            raise ValueError(f"embedder must return {self.dense_size} dimensions")
        tokens = re.findall(r"\S+", text.lower())
        counts = Counter(_word_id(token) for token in tokens)
        sparse_vector = models.SparseVector(
            indices=sorted(counts), values=[float(counts[index]) for index in sorted(counts)]
        )
        chunk_index = 0
        point_id = str(
            uuid.uuid5(_POINT_NAMESPACE, f"{tenant_id}\0{doc_id}\0{version}\0{chunk_index}")
        )
        payload = {
            "tenant_id": tenant_id,
            "doc_id": doc_id,
            "content_hash": content_hash,
            "version": version,
            "is_latest": True,
            "allowed_roles": list(allowed_roles),
            "file_path": f"/{tenant_id}/{filename}",
            "page_number": 1,
            "chunk_text": text,
            "pageindex_doc_id": doc_id,
        }
        self.client.upsert(
            self.collection,
            points=[models.PointStruct(id=point_id, vector={"dense": dense_vector, "bm25": sparse_vector}, payload=payload)],
            wait=True,
        )
        self._deprecate_prior_versions(tenant_id, doc_id, version)
        return True

    def _deprecate_prior_versions(self, tenant_id: str, doc_id: str, version: int) -> None:
        self.client.set_payload(
            self.collection,
            payload={"is_latest": False},
            points=models.Filter(
                must=[
                    models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant_id)),
                    models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id)),
                    models.FieldCondition(key="version", range=models.Range(lt=version)),
                ]
            ),
            wait=True,
        )

    def soft_delete(self, tenant_id: str, doc_id: str) -> None:
        self.client.set_payload(
            self.collection,
            payload={"is_latest": False},
            points=self.document_filter(tenant_id, doc_id),
            wait=True,
        )

    @staticmethod
    def _rbac_filter(
        tenant_id: str, user_roles: Sequence[str], file_path_prefix: str | None = None
    ) -> models.Filter:
        effective_roles = list(dict.fromkeys(["public", *user_roles]))
        must = [
            models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant_id)),
            models.FieldCondition(key="is_latest", match=models.MatchValue(value=True)),
            models.FieldCondition(key="allowed_roles", match=models.MatchAny(any=effective_roles)),
        ]
        if file_path_prefix is not None:
            must.append(
                models.FieldCondition(
                    key="file_path", match=models.MatchPrefix(prefix=file_path_prefix)
                )
            )
        return models.Filter(must=must)

    def query_points(
        self,
        *,
        tenant_id: str,
        user_roles: Sequence[str],
        dense_vector: Sequence[float],
        limit: int = 10,
        file_path_prefix: str | None = None,
    ):
        return self.client.query_points(
            collection_name=self.collection,
            query=list(dense_vector),
            using="dense",
            query_filter=self._rbac_filter(tenant_id, user_roles, file_path_prefix),
            search_params=models.SearchParams(
                quantization=models.QuantizationSearchParams(rescore=True, oversampling=2.0)
            ),
            limit=limit,
            with_payload=True,
        )

    def hybrid_search_rrf(
        self,
        *,
        tenant_id: str,
        user_roles: Sequence[str],
        dense_vector: Sequence[float],
        sparse_indices: Sequence[int],
        sparse_values: Sequence[float],
        limit: int = 10,
        file_path_prefix: str | None = None,
    ):
        access_filter = self._rbac_filter(tenant_id, user_roles, file_path_prefix)
        return self.client.query_points(
            collection_name=self.collection,
            prefetch=[
                models.Prefetch(
                    query=list(dense_vector),
                    using="dense",
                    limit=limit * 3,
                    filter=access_filter,
                    params=models.SearchParams(
                        quantization=models.QuantizationSearchParams(rescore=True, oversampling=2.0)
                    ),
                ),
                models.Prefetch(
                    query=models.SparseVector(
                        indices=list(sparse_indices), values=list(sparse_values)
                    ),
                    using="bm25",
                    limit=limit * 3,
                    filter=access_filter,
                ),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=limit,
            with_payload=True,
        )

    def build_affinity_headers(self, user_or_session_id: str) -> dict[str, str]:
        return {"X-Qdrant-Route-Affinity": user_or_session_id}
