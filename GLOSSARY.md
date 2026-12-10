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

**DocumentChunk**:
A searchable passage associated with one **DocumentVersion**, carrying the context needed to find and authorize that passage.
_Avoid_: Segment, vector record

**VectorCollection**:
A named searchable space containing **DocumentChunks** and the descriptive information needed to retrieve them.
_Avoid_: Index, vector table

**RoleAccessFilter**:
The rule that limits a search to **DocumentChunks** visible to a tenant and the roles held by the searching user.
_Avoid_: ACL query

**QuantizationTier**:
A chosen balance between the storage footprint of searchable representations and the resources used to retrieve them.
_Avoid_: Compression mode

**RouteAffinity**:
A preference for sending related searches to the same serving route so they can share locality.
_Avoid_: Sticky session

**AirGappedBundle**:
A deployable set of application images, model weights, configuration, and operator scripts that can be installed without network access.
_Avoid_: Offline package

**ChecksumManifest**:
A list of bundle files and their SHA-256 digests used to detect missing or changed content.
_Avoid_: Hash list

**MaintenanceJob**:
A scheduled operation that preserves the health and consistency of stored documents and searchable data.
_Avoid_: Housekeeping task

**OrphanDocument**:
A soft-deleted **Document** whose retained search points have reached the cleanup age and are eligible for removal from the **VectorCollection**.
_Avoid_: Stale file

**DriftAudit**:
A periodic comparison of active document indexing state and the configured search contract to identify missing points, unexpected points, or schema drift.
_Avoid_: Re-ranking audit
