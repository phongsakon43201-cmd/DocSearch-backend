# 02: Skip unchanged content and preserve changed document versions

Type: task
Status: resolved
Blocked by: 01

**What to build:** Re-uploading unchanged active content skips embedding without a quota change, while changed content becomes a new version and adjusts quota by its size delta.

- [x] Same tenant and file identifier with equal SHA-256 returns `SKIP_REEMBED` and leaves quota unchanged.
- [x] Changed content returns `EMBED_REQUIRED`, advances the version, and preserves prior version metadata.
- [x] Storage transactions capture every non-zero quota delta.

## Answer

Implemented tenant/file-scoped SHA-256 deduplication, new immutable version rows on content changes, active-size delta accounting, and signed charge/refund ledger entries. Integration tests cover equal content, changed content, smaller replacements, and preserved prior versions (`12 passed`).
