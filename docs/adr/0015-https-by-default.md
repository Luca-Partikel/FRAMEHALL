# ADR-0015: HTTPS by default, plain HTTP only as an explicit opt-in

- Status: Accepted (2026-12-08; routine decision under the owner's standing
  authorisation, the owner may revise it)
- Date: 2026-12-08
- Owner: Security; implemented by Backend and Installer/DevOps

## Context

[ADR-0006](0006-authentication-and-sessions.md) gives Studio its tokens in
`HttpOnly; Secure; SameSite=Strict` cookies.
[ADR-0014](0014-deployment.md) says FRAMEHALL works on a local network
without a domain and that HTTPS is optional.

The two conflict. Browsers do not store `Secure` cookies for `http://`
origins other than `localhost`, so cookie sessions fail on a plain-HTTP LAN
address. Dropping the `Secure` attribute instead would send passwords,
refresh tokens and CSRF tokens in clear text across the home network, where
anyone on the same Wi-Fi (guests, compromised devices) can read them
(threat model AUTH-06, decision D-1). Native apps have the same problem with
bearer tokens over HTTP (APPLE-03).

## Decision

1. **HTTPS is the default for every installation, including LAN-only
   ones.** The installer offers, in this order: a public certificate when
   the server has a domain (managed Caddy with ACME); a certificate from
   Caddy's internal certificate authority for LAN-only servers, with a
   guided step to trust it on each device; or a certificate the operator
   already has (existing reverse proxy).
2. **Core enforces it.** In `production`, cookies are always `Secure`
   (`FRAMEHALL_COOKIE_SECURE=always` is the production default; `auto`
   remains the default in `development` and `test`). A browser login over
   plain HTTP is refused with a problem response (`https_required`) that
   explains the fix, instead of failing silently because the browser
   dropped the cookies. Requests from loopback addresses are exempt so that
   development and on-host tools keep working; "loopback" means the client
   address after trusted-proxy resolution, so a reverse proxy on the same
   host must be listed in `FRAMEHALL_TRUSTED_PROXIES` (the installer does
   this for the Caddy it manages).
3. **Plain HTTP is an explicit opt-in** for LAN-only installations
   (`FRAMEHALL_COOKIE_SECURE=auto` or `never` set by the administrator, or
   the equivalent installer choice). When it is active:
   - Core logs a warning at every start;
   - the authenticated server status reports insecure transport, and Studio
     shows a permanent warning banner to administrators;
   - the Apple apps warn before signing in to an `http://` server.
4. Native apps never offer "accept any certificate". Self-signed or
   internal-CA servers are handled by trusting the CA on the device or by
   trust-on-first-use pinning of the server certificate with explicit
   confirmation.

## Alternatives considered

- **HTTPS always, no plain HTTP at all:** safest, but every installation
  needs certificate handling before the first login, and some home setups
  (old TVs, quick tests) cannot trust an internal CA. Kept as the
  recommended setting, not a hard requirement.
- **Plain HTTP by default (`Secure` only when the request is HTTPS):**
  simplest setup, but credentials and tokens cross the LAN in clear text by
  default, without the administrator ever deciding that.

## Consequences

- The installer must provide certificate handling for LAN installations
  (WP-I3, WP-I6) and explain how to trust the internal CA on browsers and
  Apple devices.
- Backend changes the production default of `FRAMEHALL_COOKIE_SECURE`,
  adds the `https_required` response and the insecure-transport status
  (WP-B2, WP-B7); Studio shows the banner (WP-F5); Apple apps implement the
  warning and certificate trust flow (WP-A1).
- Security tests (WP-SEC3) cover: `Secure` cookies in production,
  `https_required` over plain HTTP, the loopback exemption and the opt-in.
- Supersedes the "HTTPS optional" wording of ADR-0014 for browser and app
  sessions; serving media to devices on the LAN is otherwise unchanged.
