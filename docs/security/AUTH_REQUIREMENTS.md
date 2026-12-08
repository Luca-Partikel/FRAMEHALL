# Authentication, session and authorisation security requirements

- Work package: WP-SEC1 (input for B2, B3, B4 and B6; verified in SEC3)
- Owner: Security workstream; implementation by Backend
- Version: 2, 2026-12-08 (PIN-1: exactly 4 digits, owner decision; PIN-4 added)
- Builds on: [ADR-0006](../adr/0006-authentication-and-sessions.md) and
  [ADR-0007](../adr/0007-api-conventions.md); risks in
  [THREAT_MODEL.md](THREAT_MODEL.md) §5.2–§5.4

ADR-0006 decides the shape of authentication in FRAMEHALL. This document
turns it into testable requirements with concrete values. Requirements marked
**(amends ADR-0006)** or **(amends ADR-0007)** go beyond the accepted ADR;
Backend and the CTO accept or change them before B2 is implemented, and the
ADR is updated in the same pull request. Chapter references are to OWASP ASVS
5.0 (V3 Web Frontend Security, V4 API and Web Service, V6 Authentication, V7
Session Management, V8 Authorization, V11 Cryptography, V16 Security Logging
and Error Handling); SEC3 verifies against level 2.

Nothing in this document is implemented yet.

## 1. Passwords (V6, V11)

| Id | Requirement |
| --- | --- |
| PW-1 | Hash with Argon2id through argon2-cffi `PasswordHasher` using its default profile (RFC 9106 low-memory: time cost 3, memory 64 MiB, parallelism 4, 16-byte salt, 32-byte hash). Operators of very small hosts may lower the cost, never below the OWASP minimum (memory 19 MiB, time cost 2, parallelism 1). Call `check_needs_rehash` after every successful login and store the new hash. |
| PW-2 | Hashing and verification run outside the event loop in a bounded pool (default: number of CPUs, at most 4 concurrent operations). Rate limits (RL-1) are checked before any hashing. |
| PW-3 | Length: at least 15 characters for SUPERADMIN and ADMIN, at least 8 characters for USER and CHILD (NIST SP 800-63B-4 requires 15 for single-factor use; ASVS 5.0 requires 8 and recommends 15). Accept at least 64 characters, reject more than 256 characters. Any Unicode is allowed, including spaces; normalise with NFKC before hashing. |
| PW-4 | No composition rules and no periodic expiry. A change is forced only for temporary passwords (PW-7) or evidence of compromise. |
| PW-5 | Reject passwords from a bundled list of common passwords (licence compatible with AGPL-3.0, at least 10,000 entries) and passwords equal to or containing the user name, the server name or "framehall". No online breach lookup by default (no mandatory third-party service); an optional, administrator-enabled range query can be added later. |
| PW-6 | Changing one's own password requires the current password, revokes all other sessions of the account and writes an audit event. |
| PW-7 | Administrators reset a password by setting a temporary password that must be changed at the next login. Existing passwords are never shown or recoverable. |
| PW-8 | Recovery when no SUPERADMIN can log in: a host-side command (for example `framehall users reset-password <name>`) that needs a shell on the server, prints a temporary password once and writes an audit event. No e-mail recovery is required. |

## 2. First-run setup (V6)

| Id | Requirement |
| --- | --- |
| SU-1 | While no active SUPERADMIN exists, Core holds exactly one setup token: 32 bytes from `secrets.token_urlsafe(32)`, written to `<config>/setup-token` with mode 0600, stored in the database only as a SHA-256 hash. |
| SU-2 | The token is valid until it is used or 24 hours have passed; an expired token is replaced on the next start. |
| SU-3 | Consuming the token and creating the SUPERADMIN happen in one transaction protected by an advisory lock or a unique constraint, so two concurrent setup requests cannot both succeed. |
| SU-4 | After setup, setup endpoints answer 409 (or 404) and the token file is deleted. |
| SU-5 | Setup attempts are limited to 10 per client IP per 15 minutes. |
| SU-6 | **(amends ADR-0006)** The log records that a token was created, its file path and the setup URL without the token. The installer reads the file and shows the full URL. If Backend keeps logging the token, it is logged once at creation and SU-2 limits the exposure (THREAT_MODEL D-3). |

## 3. Tokens and sessions (V7, V11)

| Id | Requirement |
| --- | --- |
| SE-1 | Access and refresh tokens are 32 random bytes from `secrets`, URL-safe encoded, with a type prefix (`fhat_` for access, `fhrt_` for refresh) so that secret scanners and log redaction can recognise them. Only the SHA-256 hash is stored; lookups are by hash. |
| SE-2 | Access tokens live 15 minutes. Refresh tokens live 30 days and are rotated on every use (ADR-0006). **(amends ADR-0006)** Every session also has an absolute lifetime, configurable, default 90 days for browser sessions and 365 days for native device sessions; after it the user logs in again. |
| SE-3 | Refresh rotation marks the old refresh token as used. Presenting a used token revokes the whole session (token family) and writes an `auth.refresh_reuse` audit event. **(amends ADR-0006)** Exception for concurrent refreshes (two browser tabs): if the used token was rotated less than 10 seconds ago and its successor has not been used yet, the request fails with 401 and code `stale_refresh_token` without revoking; no tokens are returned. |
| SE-4 | Every authenticated request loads its session; revocation takes effect on the next request. Sessions are revoked on logout, on password change (other sessions), when the user is disabled and by explicit revocation. |
| SE-5 | Sessions record device name, platform, creation time, last use (updated at most every 5 minutes) and last client IP. Users list and revoke their own sessions; administrators revoke any user's sessions. |
| SE-6 | Tokens never appear in URLs, logs, error responses or audit events. |
| SE-7 | **(amends ADR-0006)** Sensitive operations require the password to have been entered in the same session within the last 10 minutes: changing one's password, creating or promoting administrators, changing security settings, adding or changing storage roots, managing provider credentials and installing plugins. |
| SE-8 | **(amends ADR-0006)** Media URLs that players fetch without custom headers (Direct Play, HLS playlists and segments) carry a separate playback token: random, bound to the session, the media version and the playback session, valid for at most the playback session plus a short grace period, revoked with the session. Access logs never record query strings of media URLs. |
| SE-9 | **(proposed for a later work package)** TV device authorisation: the TV requests a code, a signed-in user approves it in Studio or the iOS app, and the TV receives its own session. Codes are 8 characters from an unambiguous alphabet, valid 10 minutes, single use and rate-limited (pattern of RFC 8628). |

## 4. Browser transport (V3, V7)

| Id | Requirement |
| --- | --- |
| BR-1 | Studio receives the access token in `__Host-fh_access` (`Path=/`) and the refresh token in `__Secure-fh_refresh` with `Path=/api/v1/auth`, both `HttpOnly; Secure; SameSite=Strict` with `Max-Age` matching the token lifetime. Logout clears both. |
| BR-2 | CSRF: each session has a random CSRF secret (stored as a hash). It is returned in the body of the login and refresh responses and by the current-session endpoint; Studio sends it in the `X-CSRF-Token` header on `POST`, `PUT`, `PATCH` and `DELETE`, and Core compares in constant time. In addition, unsafe requests with an `Origin` header that is not the server's own origin, or with `Sec-Fetch-Site: cross-site`, are rejected. |
| BR-3 | A request with `Authorization: Bearer` is authenticated by that header only; cookies on the same request are ignored and no CSRF token is required. Native apps always use bearer tokens. |
| BR-4 | Plain HTTP ([ADR-0015](../adr/0015-https-by-default.md)): browsers do not store `Secure` cookies for `http://` origins other than `localhost`. Studio is served over HTTPS by default, including on the LAN; in production cookies are always `Secure`, and a browser login over plain HTTP from a non-loopback client gets a problem response `https_required`. A plain-HTTP mode is an explicit administrator opt-in that drops the cookie prefixes and the `Secure` attribute, logs a warning at every start and shows a permanent warning in Studio and the apps. |
| BR-5 | Authentication and personal-data responses carry `Cache-Control: no-store`. |
| BR-6 | **(amends ADR-0007)** WebSocket authentication: Studio requests a socket ticket (`POST`, cookie and CSRF authenticated) that is single use, valid 30 seconds and bound to the session, and sends it as the first message. Native apps send their access token as the first message. Core checks `Origin` on browser connections and closes sockets that do not authenticate within 5 seconds (THREAT_MODEL D-2). |

## 5. Brute-force protection (V6)

| Id | Requirement |
| --- | --- |
| RL-1 | Login per account: after 5 consecutive failures, each further attempt waits an exponentially growing delay (1 second doubling, at most 15 minutes) before it is evaluated; success resets the counter. No permanent lockout, so attackers cannot lock the owner out. Login per client IP: 20 attempts per 5 minutes across all accounts, then 429 with `Retry-After`. |
| RL-2 | Refresh: 60 requests per session per minute. |
| RL-3 | Setup: SU-5. |
| RL-4 | Profile PIN: 5 failures lock the profile for 15 minutes in that session; 10 failures within 24 hours lock it until the account password is entered again. Both write audit events. |
| RL-5 | Counters live in Valkey with expiry. If Valkey is unavailable, an in-process limiter takes over; limits never fail open. |
| RL-6 | The client IP comes only from the trusted-proxy configuration (THREAT_MODEL F-04). |
| RL-7 | Unknown user and wrong password produce the same response; for unknown users a dummy hash is verified so that timing does not reveal the difference. |

## 6. Accounts (V6, V8)

| Id | Requirement |
| --- | --- |
| AC-1 | User names are unique after NFKC normalisation and case folding; display names are separate and not unique. |
| AC-2 | The last active SUPERADMIN cannot be demoted, disabled or deleted (ADR-0006). |
| AC-3 | Disabling a user revokes all sessions and closes their sockets. |
| AC-4 | Nobody grants a role above their own; only a SUPERADMIN creates or promotes administrators. |

## 7. Authorisation (V8)

| Id | Requirement |
| --- | --- |
| AZ-1 | Deny by default: every route under `/api/v1` requires an authenticated session, except an explicit public list (system info, login, refresh, setup while no SUPERADMIN exists, the OpenAPI document when enabled). Health endpoints live outside `/api/v1`. |
| AZ-2 | Every endpoint declares one permission from a fixed set; the role-to-permission mapping lives in one module. SEC3 adds a route inventory test (no route without a permission or public listing) and an endpoint × role matrix test. |
| AZ-3 | Object-level checks in the service layer: queries are scoped to the caller's own objects or to visible content; objects of other users answer 404. |
| AZ-4 | The active profile is stored on the session. Selecting a profile requires that the account owns it and, if set, its PIN. CHILD accounts select only child profiles. Restriction fields (`max_age_rating`, `is_child`) are changed only by ADMIN or SUPERADMIN, never from a child account or child profile. |
| AZ-5 | One content restriction helper is applied to every content query: lists, search, details, artwork, collections, continue watching, playback and streaming, event audiences and offline download authorisation. Content without an age rating is hidden from child profiles by default. |
| AZ-6 | Role and disabled flag are read from the database with the session on every request; there is no cached authorisation decision. |

## 8. Profile PINs (V6, V11)

| Id | Requirement |
| --- | --- |
| PIN-1 | **(amends ADR-0006)** PINs are exactly 4 digits (owner decision, 2026-12-08). Clients may submit on the fourth digit; the server checks the format and RL-4 applies to every attempt. A PIN selects a profile inside an authenticated session; it is not an authentication factor for the account. With 10,000 values, RL-4's limit of 10 failures before the account password is needed keeps a blind guess at 0.1 % per lockout. |
| PIN-2 | PINs are stored as Argon2id over HMAC-SHA256(pepper, PIN). The pepper is a server secret in the configuration directory (mode 0600), not in the database, so a database dump or backup alone does not allow trivial offline guessing of the small PIN space. |
| PIN-3 | Attempt limits: RL-4. |
| PIN-4 | Recommended: refuse the PINs guessed first, one digit repeated (`0000`, `1111`, ...) and straight runs (`0123` to `6789`, `9876` to `3210`), with a plain message. |

## 9. Audit events (V16)

| Id | Requirement |
| --- | --- |
| AU-1 | Audit events with actor, session id, client IP and time are written for: setup completed; login success and failure (user id when known); refresh token reuse; logout; session revocation (and by whom); password change and reset; user created, disabled, deleted or role changed; profile restriction changes; PIN lockouts; re-authentication; server and security settings changes; storage root changes; provider credential changes. Events never contain passwords, PINs, tokens or CSRF secrets. |

## 10. Verification (SEC3)

| Area | Tests in `core/tests/security/` |
| --- | --- |
| PW, RL | Wrong password, unknown user (same response), 429 with `Retry-After`, delays after repeated failures, length and blocklist rejection, rehash on parameter change |
| SU | No default credentials, token required, single use under concurrency, expiry, endpoints closed after setup |
| SE | Rotation, reuse revoking the family, stale-refresh grace, revocation on logout, password change and disable, tokens absent from logs and URLs |
| BR | Cookie attributes and prefixes, CSRF required for cookie requests and ignored for bearer requests, `Origin` and `Sec-Fetch-Site` rejection, `no-store` |
| AZ, AC, PIN | Route inventory, endpoint × role matrix, IDOR per resource type, mass assignment, last SUPERADMIN, child profile selection, restriction enforcement per content surface, PIN lockout |
| AU | Each listed event written, no secrets in events |
