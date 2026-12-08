# ADR-0006: Authentication, sessions and authorisation

- Status: Accepted
- Date: 2026-12-08
- Owner: Backend, reviewed by Security

## Decision

- **Passwords and PINs:** Argon2id (argon2-cffi), parameters reviewed by
  Security; rehash on login when parameters change. PINs are exactly 4
  digits (amended 2026-12-08: apps check a PIN as soon as the fourth digit is
  in), not one digit repeated or a straight run; hashed, rate-limited and
  locked after repeated failures. PINs set earlier with up to 8 digits keep
  working until they are changed.
- **First run:** no default credentials. When no SUPERADMIN exists, Core
  generates a one-time setup token and writes it to `<config>/setup-token`
  (mode 0600). The log names the file, never the token; `framehall
  setup-token` prints a new one. Creating the first SUPERADMIN requires it
  and consumes it.
- **Tokens:** opaque random tokens (256 bit) stored only as SHA-256 hashes.
  Access token TTL 15 minutes; refresh token TTL 30 days, rotated on every
  refresh; reuse of a rotated refresh token revokes the whole session
  (token family). Sessions are device-bound (`auth_sessions` row with device
  name, platform, last seen) and can be listed and revoked by the user and
  admins; revocation is immediate because every request checks the database
  (with a short Redis cache if profiling shows a need).
- **Transport:** native apps send `Authorization: Bearer`. Studio receives the
  tokens in `HttpOnly; Secure; SameSite=Strict` cookies and sends a CSRF token
  header on state-changing requests; cross-site cookie requests are rejected.
  In production cookies are always `Secure` and browser sign-in over plain
  HTTP fails with `https_required`, unless the administrator explicitly opts
  in to plain HTTP (ADR-0015).
- **Roles:** `superadmin`, `admin`, `user`, `child`. Permissions are a fixed
  set mapped from roles and checked by FastAPI dependencies on every endpoint.
  The last active SUPERADMIN cannot be demoted, disabled or deleted.
- **Profiles:** each account has one or more profiles. A session has at most
  one active profile, selected with its PIN if set. Content filtering uses the
  stricter of the account role restrictions and the profile's
  `max_age_rating` (minimum age in years); `child` accounts can only use
  child profiles and cannot change restrictions.
- **Brute force:** Redis-backed rate limits per client IP on login, refresh,
  PIN entry and setup, and on failed logins per account and client IP (so an
  attacker elsewhere cannot lock the owner out); client IP from proxy headers
  only when the proxy is in `FRAMEHALL_TRUSTED_PROXIES`.
- **Password policy:** 12–256 characters, 15 for SUPERADMIN and ADMIN; no
  username, server name or product name in the password, not on a bundled
  list of common passwords (also not with digits or symbols around it), no
  repeated short unit and no run along the alphabet, the digits or a
  keyboard row. Passwords chosen by someone else
  (administrator, recovery command) are temporary and must be changed
  before the account can do anything else.
- **Sensitive operations** (creating or promoting administrators, resetting
  an administrator's password or enabling an administrator again, later
  security settings, storage roots and provider credentials) need the
  password entered in the same session within 10 minutes.
- **Session lifetime:** besides the rotating refresh token, every session
  has an absolute end (default 90 days for browsers and any session kept in
  cookies, 365 days for apps holding bearer tokens).
- **Recovery:** `framehall users reset-password` on the server host sets a
  temporary password when nobody who could reset it can sign in.

## Alternatives considered

- JWT access tokens: no database lookup, but revocation needs deny-lists and
  key management; not worth it at home-server scale.
- A full OAuth 2.1 authorization server: needed only for third-party clients;
  can be added later without changing the session model.

## Consequences

One indexed lookup per request. Logout everywhere, device management and
child restrictions are straightforward and enforced server-side.

## Revisions

- 2026-12-08: after Security's review of the first implementation the setup
  token is no longer logged, the failed-login counter is keyed by account
  and client IP, administrators need 15-character passwords, and production
  defaults to HTTPS-only browser sessions (ADR-0015).
- 2026-12-08 (WP-B3): common-password list, temporary passwords,
  re-authentication for sensitive operations, absolute session lifetime,
  host recovery command and NFKC case-folded usernames, as Security's review
  of WP-B2 required (AUTH_REQUIREMENTS PW-5 to PW-8, SE-2, SE-7, AC-1).
  After Security's review of WP-B3: derived weak passwords, re-authentication
  for taking over administrator accounts, and the browser lifetime for every
  cookie session.
