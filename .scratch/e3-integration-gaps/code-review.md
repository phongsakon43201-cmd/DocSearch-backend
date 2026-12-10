# Two-axis code review

Fixed point: `HEAD` (`d05c09cacb1f0e893542a905ff1f0a06b5c75e4e`), reviewing the uncommitted changes and new effort files.

## Standards

**Documented-standard violations: 0.** The change adds no dependencies, uses standard-library scrypt and HMAC, follows the glossary, and does not alter the protected handoff artifacts.

**Judgement-call smells: 1.** Possible Divergent Change in `src/docguru_backend/api.py`: unrelated auth, documents, projects, members, chat-log, settings, and CORS handlers are grouped in `create_app()`. This is a maintainability concern, not a documented-standard breach.

## Spec

**Findings before review follow-up:**

1. Identical-content reuploads could leave Qdrant's role payload stale after PostgreSQL roles changed. **Fixed:** uploads now update active Qdrant role payloads without re-embedding, with an API regression test.
2. Project `top_k` and `threshold` directly affect retrieval. `system_prompt`, `answer_language`, and memory preferences are persisted and forwarded as query context, but this service has no LLM answer generation or conversational memory implementation. This remains a documented Engineer 2 boundary limitation.
3. Completed issue files needed resolved status and answer notes. **Fixed:** all five tickets are resolved with implementation findings.

No material unrequested scope was found.

**Totals:** Standards: 0 hard findings, 1 judgement-call smell. Spec: 1 remaining partial requirement; the role-sync and ticket-status findings were fixed.
