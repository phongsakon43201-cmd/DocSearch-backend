# DocGuru / DocSearch Engineer 2 Backend & Infra

This repository contains the DocSearch Engineer 2 backend and infrastructure starter kit for DocGuru, including Qdrant configuration, PST extraction, storage/versioning prototypes, webhook/MCP stubs, and the eight-week backend and infrastructure roadmap.

## Strict Commercial License Policy

- Core production dependencies and tools may use MIT, Apache 2.0, BSD, or the OSI-approved permissive PostgreSQL License. OpenMDW-1.1 is approved for the designated OpenThai OCR model. BSD-licensed dependencies remain subject to the approved starter-kit dependencies.
- `pypff` (`libpff-python`) may be used only as an unmodified, external LGPL library. Do not fork, patch, or incorporate its source into this project.
- Never introduce AGPL tools, including MinerU, PyMuPDF, and Marker, or Dify into the production stack.

## Runtime environments

- `docker-compose.yml` is the DGX Spark / production-oriented compose file. Keep Qdrant's 16G memory limit and the GPU services there.
- `docker-compose.local.yml` is the local Windows development override. It sets Qdrant to CPU-only operation with a 4G memory limit. Use it together with the base compose file for local development.

## Agent skills

### Issue tracker

Issues live as Markdown files under `.scratch/<feature>/`; Wayfinder maps and child tickets use the conventions in `docs/agents/issue-tracker.md`.

### Domain docs

This is a single-context repository. Read `GLOSSARY.md` and relevant records in `docs/adr/` at the repository root as described in `docs/agents/domain.md`.
