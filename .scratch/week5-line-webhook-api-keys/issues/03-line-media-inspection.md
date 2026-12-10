# 03: Process LINE media through adapter seams

**Type:** task
**What to build:** A queued LINE media job fetches content and hands it to a receipt inspector asynchronously, recording its outcome for the tenant.
**Blocked by:** 02
**Status:** ready-for-agent

- [ ] Runtime-checkable content-fetcher and receipt-inspector Protocols have injectable implementations.
- [ ] The HTTPX content adapter fetches LINE Content API media; the default inspector is a clean stub.
- [ ] Background processing computes a SHA-256 content hash and stores `COMPLETED` with result JSON on success.
- [ ] Fetch and inspection failures store `FAILED` with an error message.
- [ ] No OCR or duplicate-receipt AI logic is implemented inside Engineer 2.
