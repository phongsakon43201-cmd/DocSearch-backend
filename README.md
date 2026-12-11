# DocSearch / DocGuru Backend & Infrastructure

DocGuru provides a tenant-aware document search backend for **Cloud SaaS** and **air-gapped on-premise deployments on NVIDIA DGX Spark**. This repository contains the backend API, document storage and quota lifecycle, Qdrant search configuration, integrations, Compose services, and air-gap packaging and operator scripts.

The production Compose stack includes PostgreSQL 17, Qdrant 1.20.3, Valkey 8, Docling Serve, and optional GPU inference and OCR profiles. The application API is implemented in `src/docguru_backend/`; this repository does not include a frontend.

## Quickstart

### Local development — Windows + Docker Desktop

Run these commands from the repository root in PowerShell. Docker Desktop must be running with Compose enabled.

```powershell
Copy-Item .env.example .env
# For the local Compose override, set DATABASE_URL in .env to:
# postgresql://docguru:docguru_local@localhost:5432/docguru
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d

py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
```

The local override runs Qdrant CPU-only with a 4 GB memory limit; PostgreSQL and Valkey are also included. The test suite currently reports **74 passed**. To start the FastAPI app locally after services are available, run:

```powershell
.\.venv\Scripts\python.exe -m uvicorn docguru_backend.api:app --app-dir src --host 127.0.0.1 --port 8000
```

To exercise the containerized API locally, configure a real `AUTH_TOKEN_SECRET` in `.env` and start the base stack with its local override:

```powershell
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build backend reverse-proxy
curl.exe -k https://localhost:8443/healthz
curl.exe -k https://localhost:8443/readyz
```

The local proxy uses Caddy's internal CA. Production Cloud SaaS deployments set `DOMAIN` to a public DNS name and `TLS_MODE=auto` so Caddy obtains HTTPS certificates automatically. Air-gapped deployments can use `TLS_MODE=internal`, or `TLS_MODE=cert` with `TLS_CERT_FILE` and `TLS_KEY_FILE` pointing to files mounted from `certs/`. `UVICORN_WORKERS` defaults to four; the backend runs as a non-root user and applies migrations before starting workers. `/healthz` reports process liveness; `/readyz` reports PostgreSQL, Qdrant, and Valkey dependency status.

### Production / NVIDIA DGX Spark

For a connected host, copy `.env.example` to `.env`, replace the `CHANGE_ME` values, ensure the model paths and credentials match the deployment, then start the production Compose stack. Enable profiles as needed:

For a guided, repeatable `.env` setup on a connected DGX Spark host, run [`scripts/dgx-env-setup-wizard.sh`](scripts/dgx-env-setup-wizard.sh).

```bash
cp .env.example .env
# Edit .env before starting services.
docker compose --env-file .env -f docker-compose.yml up -d
# Optional GPU inference services:
docker compose --env-file .env -f docker-compose.yml --profile gpu up -d
# Optional OCR services:
docker compose --env-file .env -f docker-compose.yml --profile ocr up -d
```

The production Compose file sets Qdrant's memory limit to 16 GB and reserves GPU resources for GPU services. For an **air-gapped install**, use a packaged bundle with its manifest, offline images, models, and checksums. From the extracted bundle root on DGX Spark, run the operator wizard; it configures `.env`, verifies checksums and Docker's NVMe data-root, then starts the selected services through `scripts/airgap_boot.sh`:

```bash
bash scripts/dgx-airgap-install-wizard.sh
```

The wizard expects bundle files such as `bundle_manifest.json` and `SHA256SUMS`; it is not a bootstrap command for an unpackaged source checkout.

Build the backend image for the target architecture and pull Caddy before creating an air-gapped bundle; the packager includes both images from the production Compose file and verifies they are `linux/arm64` for DGX Spark:

```bash
docker compose -f docker-compose.yml build backend
docker pull --platform linux/arm64 caddy:2-alpine
python3 scripts/airgap_packager.py --model <typhoon-dir> --model <bge-dir> --model <typhoon-ocr-dir> --model <openthai-dir>
```

## Backend modules and interfaces

| Area | Verified implementation |
| --- | --- |
| Storage API | `src/docguru_backend/api.py` exposes tenant, document, quota, API-key, and chat-export routes. `StorageService` computes SHA-256 content hashes, versions documents, skips unchanged uploads, and refunds active storage quota immediately on deletion. |
| Search and access control | Qdrant collection `docsearch_prod` uses 1,024-dimensional dense vectors, TQ4 pinned 4-bit quantization, sparse BM25 vectors with IDF, and tenant/role/latest-version hard filters in `QdrantStore`. |
| Query API | `POST /v1/query` performs tenant-scoped retrieval and applies the Qdrant role access filter; requests can supply `X-API-Key` authentication. |
| Chat export | `GET /v1/tenants/{tenant_id}/chat-logs/export` streams CSV. |
| LINE webhook | `POST /webhooks/line` verifies the LINE signature, queues supported media events, and processes them through the receipt-inspection adapter seam. |
| API key lifecycle | Create, list, revoke, and delete keys under `/v1/tenants/{tenant_id}/api-keys`; keys support `query`, `ingest`, and `admin` scopes. |
| MCP | `/mcp` accepts JSON-RPC `tools/list` and `tools/call`; `/mcp/tools` and `/mcp/tools/call` are also implemented. The available tool is `search_knowledge_base`. |
| Rate limiting | `RateLimiter` uses a Valkey 8 sliding window (60 requests per 60 seconds per API key by default) and falls back to a process-local in-memory limiter when Valkey is unavailable. |
| Adapter protocols | `TabularQueryAdapter` (`duckdb_router.py`), `RerankerAdapter` (`rerank_client.py`), and `ReceiptInspectorAdapter` (`line_webhook_service.py`) define integration seams. |

## Tests and Eval #4 / #5

The repository test suite was run with `.venv\Scripts\python.exe -m pytest -q`: **74 passed**.

The committed [Eval #4/#5 report](docs/reports/eval4_eval5_report.md) records these measured results:

- **Eval #4 RBAC:** all 37 unauthorized cases were blocked (25 role-denied, 6 cross-tenant, and 6 soft-deleted); **100% block rate, 0 leaks, and 0 query errors**. Six authorized controls passed.
- **Eval #5 latency:** at concurrency 10, **p95 was 124.526 ms** (40 requests, 0 errors); the report's c=1 p95 was 37.270 ms. These are local Windows/Docker measurements, not a DGX performance guarantee.
- **Eval #5 vector payload model:** TQ4's analytical payload was 10.24 MB vs. 81.92 MB for Float32, an **87.5% analytical reduction**. In the measured 20,000-vector run, total process VmRSS fell 45%, while RssAnon and Qdrant allocator metrics did not show a reduction; see the report's caveats.
- The eval report does **not** contain a license scan or a "0 license flags" result; no such metric is claimed here.

## Commercial license policy

Production dependencies and tools must follow the repository's approved policy: MIT, Apache 2.0, BSD (subject to the approved starter-kit dependencies), or the OSI-approved permissive PostgreSQL License. OpenMDW-1.1 is approved for the designated OpenThai OCR model. `pypff` (`libpff-python`) may be used only as an unmodified external LGPL library; do not fork, patch, or incorporate its source. Do not introduce AGPL tools (including MinerU, PyMuPDF, and Marker) or Dify into the production stack. The repository policy does not state an SSPL or RSAL audit result.

## Contracts and engineering references

- [Backend handoff summary](docs/contracts/HANDOFF_SUMMARY.md)
- [Frozen `docsearch_prod` contract](docs/contracts/docsearch_prod_contract.json)
- [Architecture decision records](docs/adr/)
- [Engineer 2 eight-week roadmap and reference](README_ENGINEER2.md)
