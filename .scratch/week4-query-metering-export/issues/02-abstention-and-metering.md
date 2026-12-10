# 02: Confidence abstention and atomic query metering

Type: task
Status: resolved
Blocked by: 01

**What to build:** Cloud SaaS tenants are protected by monthly query limits, while confident answers and explicit abstentions are recorded and metered consistently.

- [x] Migration adds plan and monthly query quota fields and tenant chat history.
- [x] Requests already at the Cloud SaaS limit return HTTP 429 before retrieval.
- [x] Successful retrieval/reranking atomically debits one query under a quota row lock; abstentions are debited and internal/upstream errors are not.
- [x] On-Premise tenants with a NULL query limit are unlimited.
- [x] Low-confidence results return the Thai abstention contract and are logged.
- [x] Concurrent requests cannot overrun the final available query.

## Answer

Implemented the idempotent metering/chat-history migration, pre-retrieval limit check, quota-row lock debit after successful retrieval/reranking, monthly rollover, abstention logging, and unlimited On-Premise plan behavior. Live tests pass for concurrent limit enforcement and no debit on upstream failure.
