# DocGuru Storage and Document Lifecycle

This context describes how tenants store documents, maintain document history, and account for active storage.

## Language

**Document**:
A tenant-owned file whose current state may be active or soft-deleted and whose history is represented by **DocumentVersions**.
_Avoid_: File, asset

**DocumentVersion**:
An immutable record of one content state of a **Document**, including its size and **ContentHash**.
_Avoid_: Revision, snapshot

**TenantQuota**:
The storage allowance and currently occupied active-document storage for a tenant.
_Avoid_: Storage balance

**StorageTransaction**:
A record of a change to a **TenantQuota** caused by an active document being stored or removed.
_Avoid_: Ledger event

**ContentHash**:
A content-derived identifier used to recognize identical document content.
_Avoid_: File hash

**QuotaRefund**:
The return of storage capacity to a tenant when an active **Document** is removed or reduced in size.
_Avoid_: Credit, refund transaction
