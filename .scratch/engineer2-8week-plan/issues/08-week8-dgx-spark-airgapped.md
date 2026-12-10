# Week 8: Air-gapped DGX Spark bundle and maintenance worker

Type: task
Status: blocked
Blocked by: 07

## Scope

Build an air-gapped On-Premise deployment bundle for NVIDIA DGX Spark, including Docker image export, offline model weights, and a checksum manifest. Implement scheduled maintenance for index optimization, orphan cleanup, and periodic reranking audits as data grows beyond six months. Document minimum specifications and validate real pricing inputs.

Resolve bundle layout, checksums, backup/restore policy, and maintenance cadence in an operational ADR. Verify offline load/boot and dry-run maintenance jobs. Prepare an operator installation procedure.
