# Week 5: LINE webhook, receipt deduplication, and API key CRUD

Type: task
Status: blocked
Blocked by: 04

## Scope

Extend `line_webhook_mcp_stub.py` to download LINE Content API images/documents and enqueue OCR and duplicate-receipt checks. Build secure API key create/list/revoke/delete endpoints with one-time plaintext reveal, hashed storage, and masked list output.

Resolve LINE signature verification, asynchronous processing to avoid webhook timeouts, and key hashing/scoping rules. Prototype the fetch-to-OCR and duplicate-receipt flow before production implementation.
