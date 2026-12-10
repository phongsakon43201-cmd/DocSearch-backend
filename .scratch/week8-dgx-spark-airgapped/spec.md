## Problem Statement

On-premise operators need a repeatable DGX Spark deployment that can be transferred and installed without internet access, and the backend needs scheduled maintenance and a clear recovery policy.

## Solution

Provide a versioned air-gapped bundle with container images, model artifacts, Compose files, scripts, SHA-256 verification, documented backup/restore and maintenance policies, and operator installation wizard. Add dry-run capable maintenance operations for Qdrant optimization, old soft-deleted document cleanup, and drift audit.

## User Stories

1. As an on-premise operator, I want all deployment images and model weights in a versioned bundle, so that I can install on an isolated DGX Spark.
2. As an operator, I want SHA-256 verification before image loading, so that transfer corruption is detected before deployment.
3. As an operator, I want an installation wizard with explicit confirmation gates, so that installation steps are understandable and repeatable.
4. As an operator, I want PostgreSQL and Qdrant backups to share a retention policy, so that I can restore a consistent search service.
5. As a maintainer, I want cleanup to identify soft-deleted documents older than 30 days, so that expired data does not accumulate forever.
6. As a maintainer, I want cleanup and audits to support dry-run, so that the impact can be reviewed before mutation.
7. As a maintainer, I want weekly optimization and drift audits, so that storage and index state remain observable over time.
8. As a Windows developer, I want the local CPU compose override preserved, so that existing local workflows remain usable.
9. As a bundle builder, I want every container image reference captured in one image archive, so that no registry is needed at install time.
10. As an operator, I want the bundle manifest and scripts to travel with the images, so that installs and future audits use the same release materials.
11. As a maintainer, I want cleanup to retain immutable PostgreSQL version history and storage ledger records, so that audit and quota evidence remains available after vector cleanup.
12. As an operator, I want a restore order for PostgreSQL and Qdrant, so that document metadata and vectors return as a consistent service.
13. As a maintainer, I want the drift report to identify missing and orphaned search records, so that repairs can be planned explicitly.
14. As an operator, I want each inference profile's memory reservation to be bounded, so that optional OCR services fit within DGX Spark unified memory.
15. As a downstream backend engineer, I want a stable index of frozen interfaces and a verified PST mock output fixture, so that integrations can be implemented without reverse-engineering the starter kit.

## Implementation Decisions

- The bundle has `images/`, `models/`, `compose/`, `scripts/`, `SHA256SUMS`, and `bundle_manifest.json` under `dist/docguru-dgx-bundle-<version>/`.
- Production services use pinned Qdrant 1.20.3, PostgreSQL 17, Valkey 8, Docling Serve, vLLM LLM/embedding, and opt-in OCR services.
- Maintenance operations expose optimize, cleanup, and drift-audit jobs, preview changes by default, and require explicit apply for mutations.
- Expired soft-deleted search points may be removed after 30 days; immutable PostgreSQL document versions and storage transactions remain available as audit history.
- A production bundle requires all four offline model directories and rejects image references that lack a local `linux/arm64` build; the packager never downloads weights or silently exports an incompatible image.
- PostgreSQL backups use custom format with seven daily and four weekly copies; Qdrant collection snapshots use the matching retention schedule and are created during a quiesced ingest window.
- Engineer 2 owns deployment and data maintenance contracts; OCR and application inference logic remain with their owning components.

## Testing Decisions

- Test public maintenance operations against PostgreSQL 17 and Qdrant 1.20.3, including dry-run and cleanup behavior.
- Test bundle creation in dry-run mode, manifest verification, and detection of a changed file.
- Validate all compose profiles, shell syntax, and existing starter-kit mock commands.
- Observe behavior through the bundle CLI, PostgreSQL records, and Qdrant collection interface; prior integration patterns live in the storage and Qdrant live contract tests.

## Out of Scope

- Duplicating Engineer 1 OCR, AI, or Text-to-SQL logic.
- Building Engineer 3 user interfaces.
- Automatically changing ranking or retrieval policy during drift audit.

## Further Notes

Operational policy is recorded in ADR 0003; terminology is in the root glossary.
