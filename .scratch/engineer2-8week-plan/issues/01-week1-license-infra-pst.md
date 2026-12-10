# Week 1: License, infrastructure, and PST extraction

Type: task
Status: resolved
Blocked by: none

## Scope

Complete Week 1 setup from the Engineer 2 plan: audit starter-kit dependency licenses; prepare Qdrant v1.19+ and DuckDB; set up the Python environment; run all requested module mock checks; start local CPU-only Qdrant; and verify the PST extractor path with `pypff` as an unmodified external LGPL library.

Use `.venv` with Python 3.12 and `docker-compose.yml` plus `docker-compose.local.yml` for local Windows. Preserve the base compose file's 16G Qdrant limit and GPU services. If `libpff-python` cannot install on Windows, record its exact error, install the other requirements, and do not bypass host build tool requirements.

## Completion evidence

Record the commands and outputs for package installation/license audit, all requested `--mock` checks, DuckDB/import checks, Qdrant readiness and version, and the `pypff` import outcome. Keep temporary PST output gitignored or remove it after verification.

## Answer

Week 1 setup and verification completed on Windows with Python 3.12.10 and Docker Desktop 29.10.1.

### Install and licenses

- Command: `python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt`
- Result: `Successfully installed` all seven requested direct dependencies; `libpff-python` installed from a `cp312-win_amd64` wheel without a compiler workaround.
- Installed versions and package metadata licenses: `httpx==0.29.0` BSD-3-Clause; `fastapi==0.166.0` MIT; `uvicorn==0.56.0` BSD-3-Clause; `duckdb==2.0.1` MIT; `qdrant-client==1.20.0` Apache-2.0; `libpff-python==20261030` LGPL-3.0-or-later; `pytest==9.2.0` MIT.
- Audit output: `scanned=35 flagged=[]` (no AGPL license metadata and no MinerU, PyMuPDF, fitz, Marker, or Dify package names).

### Verification outputs

All Python checks were run with `.venv\Scripts\python.exe`. The Qdrant mock was rerun with `$env:PYTHONIOENCODING='utf-8'` because the initial run printed a `UnicodeEncodeError: 'charmap' codec can't encode characters` on Thai text under the Windows cp1252 console. The UTF-8 rerun passed:

- `qdrant_v119_config.py --mock`: `[OK] 10 Payload Indexes`; `[OK] RBAC + Prefix Filter`; `[OK] Affinity Header`; `[OK] PageIndex Hybrid Run` (`"status": "OK"`).
- `pst_extractor.py --mock --out-dir ./tmp_pst`: `[OK] Extracted 1 emails -> tmp_pst/markdown & pst_manifest.json`.
- `storage_versioning_quota.py --mock`: outputs `[OK] Upload v1`, `[OK] Re-upload same` (`SKIP_REEMBED`), `[OK] Delete & Refund` (`refunded_bytes: 16000`), `[OK] Query Metering`, and `[OK] API Key Created`.
- `line_webhook_mcp_stub.py --mock`: `[OK] Rate Limiter (2 rpm): [True, True, False]`; `[OK] LINE Webhook Route`; `[OK] MCP Tool Schema`.
- DuckDB/import check: `[(1,)]`.
- pypff check: `C:\Users\Tle\Projects\docguru-backend\.venv\Lib\site-packages\pypff.cp312-win_amd64.pyd`.
- Qdrant readiness: `ready_status=200`, `version=1.20.3`, image `qdrant/qdrant:latest`.
- Container inspection: `memory_bytes=4294967296`; `devices=null (no GPU device requests)` (4G and no GPU device requests). Compose config also showed the local Qdrant limit as `4294967296` bytes; base `docker-compose.yml` was left unchanged.
- DuckDB check command: `.venv\Scripts\python.exe -c "import duckdb, qdrant_client, fastapi, httpx; print(duckdb.sql('SELECT 1 AS ok').fetchall())"`.
- pypff check command: `.venv\Scripts\python.exe -c "import pypff; print(pypff.__file__)"`.

The temporary `tmp_pst` output was removed after verification; the folder is also gitignored.



### Exact mock and import output excerpts

```text
qdrant_v119_config.py --mock
[OK] 10 Payload Indexes   : ['tenant_id', 'doc_id', 'content_hash', 'version', 'is_latest', 'allowed_roles', 'file_path', 'page_number', 'chunk_text', 'pageindex_doc_id']
[OK] RBAC + Prefix Filter : {"must": [{"key": "tenant_id", "match": {"value": "t_01"}}, {"key": "is_latest", "match": {"value": true}}, {"key": "allowed_roles", "match": {"any": ["public", "employee"]}}, {"key": "file_path", "match": {"prefix": "/hr/public/"}}]}
[OK] Affinity Header      : {'Content-Type': 'application/json', 'X-Qdrant-Route-Affinity': 'user_8821_sess_04'}
[OK] PageIndex Hybrid Run : {"status": "OK", "scoped_pageindex_ids": ["pi_56_1_2568", "pi_bot_2568"], "pageindex_result": {"queried_ids": ["pi_56_1_2568", "pi_bot_2568"], "summary": "Tree search OK for 'สรุปความเสี่ยงหมวด 2'"}}

pst_extractor.py --mock --out-dir ./tmp_pst
[OK] Extracted 1 emails -> tmp_pst/markdown & pst_manifest.json

storage_versioning_quota.py --mock
[OK] Upload v1       : {'action': 'EMBED_REQUIRED', 'file_id': 'doc_001', 'version': 1, 'delta_bytes': 16000}
[OK] Re-upload same  : {'action': 'SKIP_REEMBED', 'file_id': 'doc_001', 'version': 1, 'content_hash': '991aa8cd91636b20e2e85dd9d01cfd098c13df5558c2fbfd8c6e738d936c45f2'}
[OK] Delete & Refund : {'deleted': True, 'refunded_bytes': 16000}
[OK] Query Metering  : {'tenant_id': 't_cloud', 'queries_used': 1, 'limit': 10000} | On-Prem: {'tenant_id': 't_onprem', 'queries_used': 1, 'limit': None}
[OK] API Key Created : key_023d845005a4 dg_live_l87TQC...

line_webhook_mcp_stub.py --mock
[OK] Rate Limiter (2 rpm): [True, True, False] (3rd blocked as expected)
[OK] LINE Webhook Route  : {"status": "QUEUED_FOR_OCR_AND_ANOMALY_CHECK", "message_id": "line_msg_991", "media_type": "image", "next_steps": ["download_line_content(message_id)", "compute_sha256_and_run_ocr(typhoon_ocr)", "check_receipt_duplicate_anomaly()"]}
[OK] MCP Tool Schema     : search_knowledge_base -> required: ['tenant_id', 'user_roles', 'query']

DuckDB/import check
[(1,)]

pypff import check
C:\Users\Tle\Projects\docguru-backend\.venv\Lib\site-packages\pypff.cp312-win_amd64.pyd

License audit direct dependency lines
httpx==0.29.0: License=None; License-Expression='BSD-3-Clause'; Classifiers=['License :: OSI Approved :: BSD License']
fastapi==0.166.0: License=None; License-Expression='MIT'; Classifiers=[]
uvicorn==0.56.0: License=None; License-Expression='BSD-3-Clause'; Classifiers=[]
duckdb==2.0.1: License=None; License-Expression=None; Classifiers=['License :: OSI Approved :: MIT License']
qdrant-client==1.20.0: License='Apache-2.0'; License-Expression=None; Classifiers=['License :: OSI Approved :: Apache Software License']
libpff-python==20261030: License=None; License-Expression='LGPL-3.0-or-later'; Classifiers=[]
pytest==9.2.0: License=None; License-Expression='MIT'; Classifiers=[]
scanned=35 flagged=[]

Qdrant readiness/container check
ready_status=200
version=1.20.3
image=qdrant/qdrant:latest
image=qdrant/qdrant:latest memory_bytes=4294967296 devices=null
```

