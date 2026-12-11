"""Production ASGI entrypoint and dependency health endpoints."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from docguru_backend.local_env import load_local_env

load_local_env(Path(__file__).resolve().parents[2] / ".env")

import httpx

from fastapi import FastAPI, Response
from qdrant_client import QdrantClient

from docguru_backend.api import create_app
from docguru_backend.embeddings import deterministic_dense_embedding, embedder_mode
from docguru_backend.qdrant_store import DEFAULT_COLLECTION, QdrantStore
from docguru_ai import contract as e1_contract
from docguru_ai.adapters import (
    E1DocumentIngestionAdapter,
    E1ReceiptInspectorAdapter,
    E1RerankerAdapter,
    E1TabularQueryAdapter,
)
from docguru_ai.config import settings as e1_settings


def create_production_app() -> FastAPI:
    database_url = os.getenv(
        "DATABASE_URL", "postgresql://docguru:docguru_local@postgres:5432/docguru"
    )
    qdrant_url = os.getenv("QDRANT_URL", "http://qdrant:6333")
    collection = os.getenv("QDRANT_COLLECTION", DEFAULT_COLLECTION)
    qdrant_api_key = os.getenv("QDRANT_API_KEY") or None
    embedding_url = os.getenv("VLLM_EMBEDDING_URL")
    embedding_api_key = os.getenv("VLLM_API_KEY") or None
    embedding_model = os.getenv("EMBEDDING_MODEL", "bge-m3")
    e1_settings.qdrant_url = qdrant_url
    e1_settings.qdrant_api_key = qdrant_api_key or ""
    mode = embedder_mode()
    ingestion_adapter = E1DocumentIngestionAdapter()
    qdrant_client = QdrantClient(url=qdrant_url, api_key=qdrant_api_key)
    def vllm_embed(text: str):
        endpoint = embedding_url.rstrip("/")
        if not endpoint.endswith("/embeddings"):
            endpoint += "/embeddings" if endpoint.endswith("/v1") else "/v1/embeddings"
        headers = {"Authorization": f"Bearer {embedding_api_key}"} if embedding_api_key else {}
        response = httpx.post(
            endpoint,
            json={"model": embedding_model, "input": text},
            headers=headers,
            timeout=30.0,
        )
        response.raise_for_status()
        return response.json()["data"][0]["embedding"]

    embed = deterministic_dense_embedding if mode == "deterministic" else (
        vllm_embed if embedding_url else None
    )
    ingestion_adapter.embedder = embed
    qdrant_store = QdrantStore(
        qdrant_url,
        collection=collection,
        api_key=qdrant_api_key,
        client=qdrant_client,
        embedder=embed,
        ingestion_adapter=ingestion_adapter,
        pretokenize=lambda text: e1_contract.pretokenize(text).split(),
    )
    application = create_app(
        database_url,
        qdrant_store=qdrant_store,
        close_qdrant_client=True,
        reranker=E1RerankerAdapter(threshold=0.30),
        duckdb_router=E1TabularQueryAdapter(),
        receipt_inspector=E1ReceiptInspectorAdapter(),
    )
    application.state.qdrant_store = qdrant_store
    application.state.auth_token_secret = os.getenv("AUTH_TOKEN_SECRET", "")

    @application.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"status": "ok"}

    @application.get("/readyz", include_in_schema=False)
    async def readyz(response: Response):
        statuses: dict[str, str] = {}
        pool = getattr(application.state, "pool", None)
        try:
            if pool is None or await pool.fetchval("SELECT 1") != 1:
                raise RuntimeError("PostgreSQL is not ready")
            statuses["postgres"] = "ok"
        except Exception:
            statuses["postgres"] = "error"

        store = getattr(application.state, "qdrant_store", None)
        try:
            if store is None or not await asyncio.to_thread(
                store.client.collection_exists, store.collection
            ):
                raise RuntimeError("Qdrant collection is not ready")
            statuses["qdrant"] = "ok"
        except Exception:
            statuses["qdrant"] = "error"

        valkey = getattr(application.state, "owned_valkey", None)
        try:
            if valkey is None or not await valkey.ping():
                raise RuntimeError("Valkey is not ready")
            statuses["valkey"] = "ok"
        except Exception:
            statuses["valkey"] = "error"

        is_ready = all(status == "ok" for status in statuses.values())
        response.status_code = 200 if is_ready else 503
        return {"status": "ready" if is_ready else "degraded", "dependencies": statuses}

    return application


app = create_production_app()
