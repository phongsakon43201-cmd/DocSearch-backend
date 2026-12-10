# 01: Create a tenant quota and store the first document version

Type: task
Status: resolved
Blocked by: None (can start immediately)

**What to build:** A tenant can be bootstrapped and upload a supported document; it becomes version 1, requires embedding, consumes active quota, and leaves a charge transaction.

- [x] Tenant bootstrap creates a quota allowance and zero usage.
- [x] Upload validates supported extensions and creates a Document plus immutable DocumentVersion.
- [x] Upload returns `EMBED_REQUIRED`, version 1, and a positive quota transaction.
- [x] Invalid extension and missing tenant return stable HTTP errors.

## Answer

Implemented PostgreSQL tenant bootstrap and multipart upload through FastAPI. The Week 2 integration suite passed with upload v1, quota debit, charge ledger entry, extension rejection, and tenant lookup behavior covered (`12 passed`).
