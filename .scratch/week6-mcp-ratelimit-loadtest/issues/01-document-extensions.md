# 01: Accept Markdown and HTML documents

**Type:** task
**What to build:** Tenants can store Markdown and HTML documents using the established document lifecycle, including deduplication and immediate storage refunds.
**Blocked by:** None (can start immediately)
**Status:** resolved

- [x] `.md`, `.html`, and `.htm` uploads are accepted.
- [x] Re-uploading identical content for the same active document returns `SKIP_REEMBED` and creates no duplicate version or quota charge.
- [x] Deleting an active document immediately refunds its quota.
- [x] No Markdown or HTML extraction logic is introduced.



## Answer
All three extensions upload successfully. Same-content retries return SKIP_REEMBED without another version or quota charge, and delete immediately refunds active quota. No extraction logic was added.
