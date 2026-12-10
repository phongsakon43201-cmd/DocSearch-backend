# Week 2: Storage, SHA-256, versioning, and quota refund

Type: task
Status: open
Blocked by: 01

## Scope

Productionize `storage_versioning_quota.py` with PostgreSQL schemas and upload/delete APIs for supported document types, SHA-256 deduplication, file versioning, and immediate GB quota refund on deletion. Resolve and record entity definitions and atomic quota/refund behavior before implementation. Verify concurrent deletion/refund and unchanged-file embedding skip behavior.

Suggested workflow from `ENGINEER2_AGENT_PLAYBOOK.md`: grill with domain docs, write a spec and vertical tickets, implement test-first, then review.

