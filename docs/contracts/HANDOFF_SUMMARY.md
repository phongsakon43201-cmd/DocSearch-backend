# Engineer 2 contract handoff

This index points downstream engineers to the frozen Backend & Infra contracts. It does not redefine their behavior.

- **Search collection and payload**: [docsearch_prod contract](./docsearch_prod_contract.json), including named dense/sparse vectors, quantization, and payload indexes.
- **Tabular retrieval seam**: `TabularQueryAdapter` in [duckdb_router.py](../../src/docguru_backend/duckdb_router.py).
- **Reranking seam**: `RerankerAdapter` in [rerank_client.py](../../src/docguru_backend/rerank_client.py).
- **Receipt inspection seam**: `ReceiptInspectorAdapter` in [line_webhook_service.py](../../src/docguru_backend/line_webhook_service.py).
- **HTTP query contract**: `POST /v1/query`, implemented in [api.py](../../src/docguru_backend/api.py). The common response JSON is:

  ```json
  {
    "answer": "answer text or a legacy adapter JSON value",
    "abstained": false,
    "top_score": 0.8,
    "threshold": 0.3,
    "sources": [{"score": 0.8, "chunk_text": "..."}],
    "a2ui_blocks": [{"type": "table", "columns": ["name"], "rows": [["A"]]}]
  }
  ```

  `answer`, `abstained`, `top_score`, `threshold`, and `sources` are always returned. `a2ui_blocks` is included when a `TabularQueryResult` or `AnswerGeneratorAdapter` supplies blocks; blocks are JSON-only and may use `type: "table"` or `type: "echarts"`. Project-scoped requests also return `project_id` and `settings` with `system_prompt`, `answer_language`, `memory_enabled`, and `memory_turns`. A tabular adapter may continue returning a plain string or dictionary. After the reranker abstention gate, `AnswerGeneratorAdapter.generate(question, ranked_chunks, system_prompt=..., answer_language=...)` may provide a `GeneratedAnswer(answer_text, a2ui_blocks)`; without one, the top retrieved chunk remains the answer. Abstained requests skip generation. Generated and tabular `answer_text` is logged in chat history.
  Production `create_production_app()` configures the Qdrant embedder from `VLLM_EMBEDDING_URL` using the OpenAI-compatible `/v1/embeddings` API, `VLLM_API_KEY` when set, and `EMBEDDING_MODEL` (default `bge-m3`). If the URL is unset or embedding fails, `POST /v1/query` returns HTTP 503 with `{"error":"EMBEDDER_UNAVAILABLE"}`.
- **Engineer 3 frontend integration APIs**: authenticated signup/login/me, tenant documents, projects, members, chat logs, and project settings are implemented by the same FastAPI app. Bearer tokens use standard-library scrypt password hashes and HMAC-SHA256 signatures; configure `AUTH_TOKEN_SECRET` (minimum 32 characters). Browser origins are configured through comma-separated `CORS_ALLOW_ORIGINS`, defaulting to localhost ports 3000/5173.
- **Project query defaults**: the calibrated default abstention threshold is `0.30`; `project_settings.threshold` and a per-request `threshold` remain configurable, with the explicit request taking precedence over the project value. Project `top_k` also supplies the retrieval default. System prompt and answer language are passed to an injected answer generator; memory preferences remain returned as query context, and conversational memory is not maintained by this adapter.
- **Tenant quota endpoint**: `GET /v1/tenants/{tenant_id}/quota` retains `transactions` and `versions`, maps internal `cloud` / `on_premise` plans to `cloud_saas` / `on_prem_dgx`, and returns monthly query usage and byte / GiB storage usage and limits. On-premise query limits are `null`.
- **Tenant authorization**: quota and document listing require an active tenant member; document upload and delete require owner, admin, or manager; API key create, list, revoke, and delete require owner or admin. These endpoints require a valid Bearer token and return 401 for missing/invalid tokens or 403 when membership or role is insufficient.
- **Project documents**: document upload accepts optional multipart `project_id`; document listing accepts optional `project_id` and returns the matching project documents (tenant-wide when omitted), including `project_id` in each item. Migration 006 adds the nullable column idempotently and an active project lookup index.
- **BM25 tokenization**: `build_sparse_bm25_vector()` and `QdrantStore` accept a `pretokenize(text) -> list[str]` hook. Omitting the hook preserves whitespace splitting; a PyThaiNLP-compatible tokenizer can be supplied for Thai queries and indexed text.
- **Document ingestion**: `QdrantStore(ingestion_adapter=...)` accepts a runtime-checkable `DocumentIngestionAdapter` with `parse(filename, content) -> str`. The Engineer 1 Document Router handles `.pdf`, `.xlsx`, `.docx`, `.csv`, `.md`, `.html`, `.htm`, and image formats. UTF-8 decoding fallback is limited to plain-text/mock inputs.
- **Tenant integration data**: migration 004 adds document access roles and project association, chat project association, and PostgreSQL identity, project, tenant membership, and project settings tables.
- **MCP contract**: `/mcp`, `/mcp/tools`, and `/mcp/tools/call`, implemented in [api.py](../../src/docguru_backend/api.py).
- **PST extractor sample**: [verified mock manifest](./fixtures/pst_extractor_mock/pst_manifest.json), [rendered Markdown](./fixtures/pst_extractor_mock/markdown/pst_00001.md), and the manifest-referenced [bonus policy PDF](./fixtures/pst_extractor_mock/attachments/bonus_policy_2026.pdf), generated by `pst_extractor.py --mock` with UTF-8 output.

OCR, inference, receipt interpretation, and Text-to-SQL logic remain owned by their existing component boundaries; these adapters are integration seams only.
