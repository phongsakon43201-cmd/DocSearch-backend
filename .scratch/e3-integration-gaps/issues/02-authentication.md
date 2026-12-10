# 02: Sign up and authenticate tenant users

Type: task
Status: resolved
Blocked by: None

**What to build:** A user can register, log in, and retrieve their authenticated identity and tenant memberships using a signed bearer token.

- [x] PostgreSQL stores users with securely hashed passwords and tenant memberships with roles.
- [x] Signup, login, and current-user endpoints issue and validate HMAC-SHA256 bearer tokens using `AUTH_TOKEN_SECRET`.
- [x] Password hashing uses standard-library scrypt; token comparison is constant-time.
- [x] Live PostgreSQL 17 integration tests cover success, invalid credentials, token tampering, and `/me`.

## Answer

Implemented standard-library scrypt password storage, expiring HMAC-SHA256 bearer tokens, signup/login, invitation linking, and `/me` membership listing. Live PostgreSQL API tests cover login, invalid credentials, tampering, and identity lookup.
