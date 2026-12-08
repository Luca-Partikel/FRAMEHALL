# ADR-0006: Authentication, sessions and authorisation

- Status: Accepted
- Date: 2026-12-08
- Owner: Backend, reviewed by Security

## Decision

- **Passwords and PINs:** Argon2id (argon2-cffi), parameters reviewed by
  Security; rehash on login when parameters change. PINs are 4–8 digits,
  hashed, rate-limited and locked after repeated failures.
- **First run:** no default credentials. When no SUPERADMIN exists, Core
  generates a one-time setup token, writes it to `<config>/setup-token`
  (mode 0600) and logs it once; creating the first SUPERADMIN requires it and
  consumes it.
- **Tokens:** opaque random tokens (256 bit) stored only as SHA-256 hashes.
  Access token TTL 15 minutes; refresh token TTL 30 days, rotated on every
  refresh; reuse of a rotated refresh token revokes the whole session
  (token family). Sessions are device-bound (`auth_sessions` row with device
  name, platform, last seen) and can be listed and revoked by the user and
  admins; revocation is immediate because every request checks the database
  (with a short Redis cache if profiling shows a need).
- **Transport:** native apps send `Authorization: Bearer`. Studio receives the
  tokens in `HttpOnly; Secure; SameSite=Strict` cookies and sends a CSRF token
  header on state-changing requests.
- **Roles:** `superadmin`, `admin`, `user`, `child`. Permissions are a fixed
  set mapped from roles and checked by FastAPI dependencies on every endpoint.
  The last active SUPERADMIN cannot be demoted, disabled or deleted.
- **Profiles:** each account has one or more profiles. A session has at most
  one active profile, selected with its PIN if set. Content filtering uses the
  stricter of the account role restrictions and the profile's
  `max_age_rating` (minimum age in years); `child` accounts can only use
  child profiles and cannot change restrictions.
- **Brute force:** Redis-backed rate limits per client IP and per account on
  login, refresh, PIN entry and setup; client IP from proxy headers only when
  the proxy is in `FRAMEHALL_TRUSTED_PROXIES`.

## Alternatives considered

- JWT access tokens: no database lookup, but revocation needs deny-lists and
  key management; not worth it at home-server scale.
- A full OAuth 2.1 authorization server: needed only for third-party clients;
  can be added later without changing the session model.

## Consequences

One indexed lookup per request. Logout everywhere, device management and
child restrictions are straightforward and enforced server-side.
