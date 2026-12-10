# 03: Delete documents and refund active storage quota

Type: task
Status: resolved
Blocked by: 01

**What to build:** A tenant can soft-delete an active document and immediately regain its exact active size in storage capacity.

- [x] Delete marks the active document deleted and decrements quota by its active size.
- [x] A refund transaction is recorded atomically with deletion.
- [x] Repeated or concurrent delete cannot issue a second refund.
- [x] Missing tenant or document returns 404.

## Answer

Implemented quota-first transactional soft-delete with a conditional active-row update, exact-size refund, and a single refund ledger entry. Concurrent double-delete completed within the test timeout and refunded once; missing tenant/document returned 404 (`12 passed`).
