## Problem Statement

Engineer 3's frontend has no complete backend contract for browsing uploaded documents, signing users in, organizing tenant work into projects, managing members, reviewing chat feedback, or configuring project-specific retrieval defaults. The result is a frontend that cannot provide its main workflows against the Engineer 2 backend.

## Solution

Extend the backend with PostgreSQL-backed identity and project data, authenticated tenant APIs for the five integration gaps, and compatible extensions to document uploads and queries. Keep document storage, vector retrieval, quota accounting, and metering owned by the existing Engineer 2 services.

## User Stories

1. As a tenant user, I want to list active documents with versions, hashes, access roles, and storage totals, so that I can browse files and understand quota usage.
2. As a tenant user, I want document access roles saved during upload, so that later searches and document management use the intended roles.
3. As a new user, I want to sign up with an email and password, so that I can create an identity for the application.
4. As a returning user, I want to log in and receive a signed bearer token, so that I can access authenticated endpoints.
5. As an authenticated user, I want to inspect my identity and tenant memberships, so that the frontend can render my role-aware navigation.
6. As a tenant user, I want to list projects I own and projects shared with me, so that I can find work according to my membership.
7. As an authorized tenant user, I want to create, edit, and delete projects, so that I can manage project organization.
8. As a tenant administrator, I want to invite members by email and manage their roles, so that access stays current as teams change.
9. As a tenant user, I want to browse paginated chat logs, so that I can review prior questions and answers.
10. As a tenant user, I want to toggle or set dislike feedback for a chat answer, so that answer quality can be recorded.
11. As a tenant user, I want to delete all chat logs or only logs for one project, so that history can be cleared at the desired scope.
12. As a project owner or authorized member, I want project settings for prompts, language, retrieval depth, threshold, and memory, so that each project can configure its own assistant behavior.
13. As a tenant user, I want project settings to supply query defaults while explicit query values take precedence, so that project behavior is consistent and still overridable per request.
14. As a frontend developer, I want configurable CORS origins and documented authentication configuration, so that browser clients can call the backend safely.

## Implementation Decisions

- Add one additive PostgreSQL migration extending documents and chat history with optional project association and document roles, and creating users, projects, tenant membership, and project settings tables.
- Use the Python standard library's scrypt for password hashing and HMAC-SHA256 bearer tokens signed with `AUTH_TOKEN_SECRET`; no third-party authentication service or password package is introduced.
- Add identity, tenant role/membership, project CRUD, member CRUD, document listing, chat-log, and project-settings behavior behind FastAPI routes. Tenant-scoped operations verify the caller's membership; role-sensitive mutations require tenant admin/owner authority, with shared project visibility determined by membership.
- Preserve unauthenticated access for existing Engineer 2 routes; the new frontend routes use bearer authentication.
- Persist `allowed_roles` on documents at upload. List only active documents, and return current quota usage and limit alongside optional limit/offset pagination.
- Uploads that omit `allowed_roles` retain the existing Qdrant public-document default for Engineer 2 query compatibility; explicitly supplied roles are stored and applied to active Qdrant payloads, including identical-content reuploads. The additive column default remains `employee` for rows created outside the upload path.
- Chat history gains optional project association. Query accepts `project_id` and optional project setting overrides; project settings are fallback values only.
- Configure FastAPI CORS middleware from comma-separated `CORS_ALLOW_ORIGINS`, defaulting to localhost ports 3000 and 5173 on both localhost and 127.0.0.1.
- Keep all OCR, extraction, embedding, vector search, storage quota, and metering behavior in their existing Engineer 2 boundaries.

## Testing Decisions

- Use live PostgreSQL 17 API integration tests through HTTPX ASGI transport and the existing app lifespan, asserting observable HTTP behavior and durable results.
- Exercise five vertical seams: document listing/upload roles; signup/login/me; project visibility and CRUD plus tenant member roles; chat-log pagination/dislike/deletion; project settings/query fallback and CORS preflight.
- Retain existing storage, query, and API tests as prior art. Test password/token behavior through the HTTP boundary rather than private helpers.

## Out of Scope

- Frontend implementation, OAuth, email delivery, password reset, tenant provisioning UX, document download, and cross-tenant administration.
- Changes to Engineer 2 extraction, OCR, embedding, Qdrant contracts, quota algorithms, or API key semantics.
- Production identity federation or managed authentication services.

## Further Notes

- This effort is constrained by the repository's strict dependency license policy. Use standard-library cryptography for passwords and bearer tokens, and do not add AGPL, SSPL, RSAL, Dify, or other prohibited tooling.
- The project tracker is local Markdown under this effort's `.scratch` directory. Tickets are ordered as independently verifiable vertical slices with explicit blocking edges.
