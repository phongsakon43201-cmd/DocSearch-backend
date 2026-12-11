from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel


COLLECTION_NAME = "docsearch_prod"
DENSE_VECTOR_NAME = "dense"
DENSE_DIMENSIONS = 1024
SPARSE_VECTOR_NAME = "bm25"
SPARSE_MODIFIER = "idf"

PAYLOAD_INDEX_SPECS: tuple[dict[str, Any], ...] = (
    {"field_name": "tenant_id", "field_schema": {"type": "keyword", "is_tenant": True}},
    {"field_name": "doc_id", "field_schema": "keyword"},
    {"field_name": "content_hash", "field_schema": "keyword"},
    {"field_name": "version", "field_schema": "integer"},
    {"field_name": "is_latest", "field_schema": "bool"},
    {"field_name": "allowed_roles", "field_schema": "keyword"},
    {"field_name": "file_path", "field_schema": {"type": "keyword", "prefix": True}},
    {"field_name": "page_number", "field_schema": "integer"},
    {"field_name": "chunk_text", "field_schema": {
        "type": "text", "tokenizer": "whitespace", "lowercase": True,
    }},
    {"field_name": "pageindex_doc_id", "field_schema": "keyword"},
)


class DocSearchChunkPayload(BaseModel):
    tenant_id: str
    doc_id: str
    content_hash: str
    version: int
    is_latest: bool
    allowed_roles: list[str]
    file_path: str
    page_number: int
    chunk_text: str
    pageindex_doc_id: str


def build_sparse_bm25_vector(
    text: str, *, pretokenize: Callable[[str], list[str]] | None = None
) -> tuple[list[int], list[float]]:
    """Build language-neutral sparse token IDs and term frequencies."""
    tokenize = pretokenize or (lambda value: value.split())
    counts = Counter(
        int.from_bytes(hashlib.sha1(token.encode("utf-8")).digest()[:4], "big")
        for token in (part.lower() for part in tokenize(text))
    )
    indices = sorted(counts)
    return indices, [float(counts[index]) for index in indices]


def build_docsearch_prod_contract() -> dict[str, Any]:
    return {
        "collection": {
            "name": COLLECTION_NAME,
            "vectors": {DENSE_VECTOR_NAME: {
                "size": DENSE_DIMENSIONS,
                "distance": "Cosine",
                "on_disk": True,
                "quantization": {"type": "tq4_pinned", "bits": "bits4", "always_ram": True},
            }},
            "sparse_vectors": {SPARSE_VECTOR_NAME: {"modifier": SPARSE_MODIFIER}},
            "hnsw_config": {"payload_m": 16, "m": 0},
        },
        "sparse_vector_contract": {
            "vector_name": SPARSE_VECTOR_NAME,
            "modifier": SPARSE_MODIFIER,
            "indices": "list[int] uint32 token IDs",
            "values": "list[float] term frequencies / weights",
            "tokenization": "Pluggable pretokenize(text) -> list[str] hook; defaults to whitespace split, lowercases tokens, and can use a PyThaiNLP-compatible tokenizer shared with Engineer 1.",
            "token_id": "First 32 bits of SHA-1 over each UTF-8 token, interpreted big-endian.",
        },
        "payload_indexes": list(PAYLOAD_INDEX_SPECS),
        "payload_schema": DocSearchChunkPayload.model_json_schema(),
    }


def export_contract(path: str | Path) -> Path:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(build_docsearch_prod_contract(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return output_path
