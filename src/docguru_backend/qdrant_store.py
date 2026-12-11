from __future__ import annotations

import uuid
from contextvars import ContextVar
from typing import Callable, Protocol, Sequence, runtime_checkable

from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import UnexpectedResponse

from docguru_backend.embeddings import EmbedderUnavailable
from docguru_backend.contracts import (
    COLLECTION_NAME,
    DENSE_DIMENSIONS,
    DENSE_VECTOR_NAME,
    DocSearchChunkPayload,
    PAYLOAD_INDEX_SPECS,
    SPARSE_VECTOR_NAME,
    SPARSE_MODIFIER,
    build_sparse_bm25_vector,
)


DEFAULT_COLLECTION = COLLECTION_NAME
_POINT_NAMESPACE = uuid.UUID("b118b663-c564-4d1e-ae07-486723e0e756")


@runtime_checkable
class DocumentIngestionAdapter(Protocol):
    def parse(self, filename: str, content: bytes) -> str: ...


@runtime_checkable
class DocumentIndexingAdapter(Protocol):
    def index_document(
        self, *, tenant_id: str, doc_id: str, version: int, content_hash: str,
        content: bytes, filename: str, allowed_roles: Sequence[str] = ("public",),
    ) -> bool: ...


class QdrantStore:
    """Own collection setup, idempotent chunk indexing, and authorized search."""

    def __init__(
        self,
        url: str,
        *,
        collection: str = DEFAULT_COLLECTION,
        dense_size: int = DENSE_DIMENSIONS,
        api_key: str | None = None,
        embedder: Callable[[str], Sequence[float]] | None = None,
        pretokenize: Callable[[str], list[str]] | None = None,
        ingestion_adapter: "DocumentIngestionAdapter | None" = None,
        client: QdrantClient | None = None,
    ) -> None:
        self.collection = collection
        self.dense_size = dense_size
        self.embedder = embedder
        self.pretokenize = pretokenize
        self.ingestion_adapter = ingestion_adapter
        self.client = client or QdrantClient(url=url, api_key=api_key)
        self._route_affinity: ContextVar[str | None] = ContextVar(
            "qdrant_route_affinity", default=None
        )
        remote = getattr(self.client, "_client", None)
        openapi = getattr(remote, "openapi_client", None)
        search_api = getattr(openapi, "search_api", None)
        api_client = getattr(search_api, "api_client", None)
        if api_client is not None:
            def add_route_affinity(request, call_next):
                affinity = self._route_affinity.get()
                if affinity:
                    request.headers["X-Qdrant-Route-Affinity"] = affinity
                return call_next(request)

            api_client.add_middleware(add_route_affinity)

    def initialize(self) -> None:
        if not self.client.collection_exists(self.collection):
            try:
                self.client.create_collection(
                    collection_name=self.collection,
                    vectors_config={
                        DENSE_VECTOR_NAME: models.VectorParams(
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
                    sparse_vectors_config={SPARSE_VECTOR_NAME: models.SparseVectorParams(
                        modifier=models.Modifier[SPARSE_MODIFIER.upper()]
                    )},
                    hnsw_config=models.HnswConfigDiff(payload_m=16, m=0),
                )
            except UnexpectedResponse as error:
                # Every Uvicorn worker initializes the shared collection on startup.
                # Treat another worker winning the create race as success.
                if error.status_code != 409 or not self.client.collection_exists(self.collection):
                    raise

        existing = self.client.get_collection(self.collection).payload_schema or {}
        for index_spec in PAYLOAD_INDEX_SPECS:
            field_name = index_spec["field_name"]
            schema = index_spec["field_schema"]
            schema = {"type": schema} if isinstance(schema, str) else schema
            field_type = schema["type"]
            if field_type == "keyword":
                field_schema = models.KeywordIndexParams(
                    type=models.KeywordIndexType.KEYWORD,
                    is_tenant=schema.get("is_tenant", False),
                    prefix=schema.get("prefix", False),
                )
            elif field_type == "integer":
                field_schema = models.IntegerIndexParams(type=models.IntegerIndexType.INTEGER)
            elif field_type == "bool":
                field_schema = models.BoolIndexParams(type=models.BoolIndexType.BOOL)
            else:
                field_schema = models.TextIndexParams(
                    type=models.TextIndexType.TEXT,
                    tokenizer=models.TokenizerType[schema["tokenizer"].upper()],
                    lowercase=schema["lowercase"],
                )
            if field_name not in existing:
                try:
                    self.client.create_payload_index(
                        self.collection,
                        field_name=field_name,
                        field_schema=field_schema,
                        wait=True,
                    )
                except UnexpectedResponse as error:
                    if error.status_code != 409:
                        raise
                    refreshed = self.client.get_collection(self.collection).payload_schema or {}
                    if field_name not in refreshed:
                        raise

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
        if isinstance(self.ingestion_adapter, DocumentIndexingAdapter):
            try:
                return self.ingestion_adapter.index_document(
                    tenant_id=tenant_id,
                    doc_id=doc_id,
                    version=version,
                    content_hash=content_hash,
                    content=content,
                    filename=filename,
                    allowed_roles=allowed_roles,
                )
            except EmbedderUnavailable:
                raise
            except (ImportError, ModuleNotFoundError) as error:
                raise EmbedderUnavailable("Configured embedder is unavailable") from error
        if self.is_unchanged(tenant_id, doc_id, content_hash):
            self._deprecate_prior_versions(tenant_id, doc_id, version)
            return False
        if self.embedder is None:
            raise EmbedderUnavailable("No document embedder is configured")

        suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        routed_extensions = {"pdf", "xlsx", "docx", "csv", "md", "html", "htm"}
        image_extensions = {
            "png", "jpg", "jpeg", "tif", "tiff", "webp", "bmp", "gif",
            "svg", "heic", "heif", "avif",
        }
        if suffix in routed_extensions or suffix in image_extensions:
            if self.ingestion_adapter is not None:
                text = self.ingestion_adapter.parse(filename, content).strip()
            elif suffix in {"csv", "md", "html", "htm"}:
                # These are text-backed formats; strict decoding keeps mock/plain-text uploads usable.
                try:
                    text = content.decode("utf-8").strip()
                except UnicodeDecodeError as error:
                    raise RuntimeError(
                        f"DocumentIngestionAdapter is required to parse .{suffix} documents"
                    ) from error
            else:
                raise RuntimeError(f"DocumentIngestionAdapter is required to parse .{suffix} documents")
        elif suffix in {"", "txt", "text"}:
            text = content.decode("utf-8", errors="replace").strip()
        else:
            raise ValueError(f"Unsupported document type .{suffix}")
        if not text:
            text = " "
        try:
            dense_vector = list(self.embedder(text))
        except EmbedderUnavailable:
            raise
        except Exception as error:
            raise EmbedderUnavailable("Configured embedder is unavailable") from error
        if len(dense_vector) != self.dense_size:
            raise ValueError(f"embedder must return {self.dense_size} dimensions")
        sparse_indices, sparse_values = build_sparse_bm25_vector(
            text, pretokenize=self.pretokenize
        )
        sparse_vector = models.SparseVector(
            indices=sparse_indices, values=sparse_values
        )
        chunk_index = 0
        point_id = str(
            uuid.uuid5(_POINT_NAMESPACE, f"{tenant_id}\0{doc_id}\0{version}\0{chunk_index}")
        )
        payload = DocSearchChunkPayload.model_validate({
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
        }).model_dump()
        self.client.upsert(
            self.collection,
            points=[models.PointStruct(id=point_id, vector={DENSE_VECTOR_NAME: dense_vector, SPARSE_VECTOR_NAME: sparse_vector}, payload=payload)],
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

    def update_document_roles(self, tenant_id: str, doc_id: str,
                              allowed_roles: Sequence[str]) -> None:
        """Update the active document payload's access roles without re-embedding it."""
        self.client.set_payload(
            self.collection,
            payload={"allowed_roles": list(allowed_roles)},
            points=models.Filter(must=[
                models.FieldCondition(key="tenant_id", match=models.MatchValue(value=tenant_id)),
                models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id)),
                models.FieldCondition(key="is_latest", match=models.MatchValue(value=True)),
            ]),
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

    def sparse_query_vectors(self, text: str) -> tuple[list[int], list[float]]:
        return build_sparse_bm25_vector(text, pretokenize=self.pretokenize)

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
        route_affinity: str | None = None,
    ):
        access_filter = self._rbac_filter(tenant_id, user_roles, file_path_prefix)
        affinity_token = self._route_affinity.set(route_affinity)
        try:
            return self.client.query_points(
            collection_name=self.collection,
            prefetch=[
                models.Prefetch(
                    query=list(dense_vector),
                    using=DENSE_VECTOR_NAME,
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
                    using=SPARSE_VECTOR_NAME,
                    limit=limit * 3,
                    filter=access_filter,
                ),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=limit,
                with_payload=True,
            )
        finally:
            self._route_affinity.reset(affinity_token)

    def hybrid_query_rrf(
        self,
        *,
        tenant_id: str,
        user_roles: Sequence[str],
        dense_vector: Sequence[float],
        sparse_indices: Sequence[int],
        sparse_values: Sequence[float],
        limit: int = 10,
        file_path_prefix: str | None = None,
        route_affinity: str | None = None,
    ):
        """Run an authorized hybrid RRF query through the Qdrant query_points API."""
        return self.hybrid_search_rrf(
            tenant_id=tenant_id,
            user_roles=user_roles,
            dense_vector=dense_vector,
            sparse_indices=sparse_indices,
            sparse_values=sparse_values,
            limit=limit,
            file_path_prefix=file_path_prefix,
            route_affinity=route_affinity,
        )

    def build_affinity_headers(self, user_or_session_id: str) -> dict[str, str]:
        return {"X-Qdrant-Route-Affinity": user_or_session_id}
