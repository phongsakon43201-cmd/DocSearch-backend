# 03: Organize projects and tenant members

Type: task
Status: resolved
Blocked by: 02

**What to build:** Tenant users can see projects shared with them, owners can manage their projects, and tenant administrators can invite members and manage their roles.

- [x] PostgreSQL stores tenant-scoped projects and memberships with ownership and role information.
- [x] Project list/create/update/delete endpoints enforce tenant membership and role-aware visibility/mutations.
- [x] Member list/invite/update/delete endpoints support email-based invitations and role management by authorized tenant admins.
- [x] Live PostgreSQL 17 integration tests cover own/shared project visibility, access denial, and member role changes.

## Answer

Implemented role-aware tenant project CRUD and shared visibility, plus owner/admin member invitation, listing, role updates, and removal. Live PostgreSQL API tests exercise project and member lifecycle behavior.
