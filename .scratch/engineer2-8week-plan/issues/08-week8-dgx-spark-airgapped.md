# Week 8: Air-gapped DGX Spark bundle and maintenance worker

Type: task
Status: resolved
Blocked by: 07

## Scope

Build an air-gapped On-Premise deployment bundle for NVIDIA DGX Spark, including Docker image export, offline model weights, and a checksum manifest. Implement scheduled maintenance for index optimization, orphan cleanup, and periodic reranking audits as data grows beyond six months. Document minimum specifications and validate real pricing inputs.

Resolve bundle layout, checksums, backup/restore policy, and maintenance cadence in an operational ADR. Verify offline load/boot and dry-run maintenance jobs. Prepare an operator installation procedure.

## Answer

Completed the air-gapped DGX Spark bundle contract, production Compose stack, offline packager and checksum verifier, maintenance operations and cron cadence, operator wizard, backup/restore runbook, and Engineer 2 handoff index. Operational decisions and the 7-daily/4-weekly PostgreSQL/Qdrant backup policy are in [ADR 0003](../../../docs/adr/0003-airgapped-bundle-backup-and-maintenance.md); implementation details are tracked in the Week 8 spec and tickets. The core tarball omits the AMD64 PaddleOCR-VL image by default; a compatible ARM64 image can be staged and explicitly included, and PostgreSQL License is now approved in `AGENTS.md`.

## Verification (2026-12-11)

- `.venv\Scripts\python.exe -m pytest -q`: `64 passed in 81.34s`.
- `.venv` package metadata audit: `scanned=39 flagged=[]` for AGPL/SSPL/RSAL license metadata and Dify/MinerU/PyMuPDF/fitz/Marker package names.
- Four UTF-8 starter-kit mocks: all exited 0. Observed Qdrant `[OK] 10 Payload Indexes`; PST `[OK] Extracted 1 emails`; storage `[OK] Upload v1`, `[OK] Re-upload same`, `[OK] Delete & Refund`, and `[OK] Query Metering`; webhook `[OK] LINE Webhook Route` and `[OK] MCP Tool Schema`.
- `docker compose -f docker-compose.yml --profile gpu --profile ocr config -q`: exit 0, no output.
- `bash -n scripts/dgx-airgap-install-wizard.sh scripts/airgap_boot.sh scripts/backup_restore.sh`: exit 0, no output.
- `git diff --check`: exit 0, no whitespace errors; Git printed only LF-to-CRLF working-copy conversion warnings. `git diff --exit-code -- docker-compose.local.yml` also exited 0.
