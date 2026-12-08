/**
 * A stateful stand-in for FRAMEHALL Core's public, setup, authentication, profile and
 * server settings endpoints, following docs/API.md. Unit tests install it as `fetch`; Playwright tests
 * answer intercepted requests with it. It has no test-runner dependencies.
 *
 * It models what Studio depends on (status codes, problem codes, response shapes), not
 * Core's internals: rate limits, for example, are a fixed number of wrong PINs. Of the
 * session cookies it sets only the readable CSRF cookie, which Studio checks before it
 * renews a session; the session itself is the fake's own state.
 */

type Role = "superadmin" | "admin" | "user" | "child";

const ROLES: readonly Role[] = ["superadmin", "admin", "user", "child"];

export interface FakeUser {
  id: string;
  username: string;
  password: string;
  role: Role;
  passwordChangeRequired: boolean;
  disabled: boolean;
}

export interface FakeProfile {
  id: string;
  displayName: string;
  isChild: boolean;
  pin: string | null;
  locked: boolean;
  wrongPins: number;
}

type CheckStatus = { status: "ok" } | { status: "error"; detail?: string };

export const SERVER_INFO = {
  product: "FRAMEHALL",
  version: "0.1.0",
  api_version: "v1",
  server_name: "Living room",
} as const;

const ALL_OK: Record<string, CheckStatus> = {
  database: { status: "ok" },
  redis: { status: "ok" },
  migrations: { status: "ok" },
};

/** The readable CSRF cookie Core sets with a session (the HttpOnly ones are not modelled). */
const CSRF_COOKIE = "framehall_csrf=fhc_test; Path=/; SameSite=Strict";
const CLEAR_CSRF_COOKIE = "framehall_csrf=; Path=/; Max-Age=0; SameSite=Strict";

const NOW = "2026-12-08T09:30:00Z";
const LATER = "2027-01-07T09:30:00Z";

let nextId = 1;
const id = (kind: string) =>
  `00000000-0000-4000-8000-${kind.repeat(4)}${String(nextId++).padStart(8, "0")}`;

export function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

export function problem(
  status: number,
  code: string,
  extra: Record<string, unknown> = {},
  headers: Record<string, string> = {},
): Response {
  return new Response(
    JSON.stringify({ type: "about:blank", title: `Problem ${code}`, status, code, ...extra }),
    { status, headers: { "Content-Type": "application/problem+json", ...headers } },
  );
}

export interface FakeCoreOptions {
  /** No administrator yet: setup is required and nobody is signed in. */
  setupRequired?: boolean;
  /** Start signed in as `anna` (default) or signed out. */
  signedIn?: boolean;
  /** Whether the signed-in session already has an active profile (default true). */
  profileSelected?: boolean;
}

export class FakeCore {
  /** `unreachable` makes every request fail like a stopped server. */
  state: "healthy" | "not_ready" | "unreachable" = "healthy";
  failingChecks: Record<string, CheckStatus> = {};
  setupRequired: boolean;
  readonly setupToken = "fhs_correct-horse";
  /** Wrong PINs before a profile locks (Core: 10 within 24 hours). */
  pinAttemptsBeforeLock = 3;
  /**
   * Wrong PINs before further tries get 429 `rate_limited` (Core: 5), or `null` for no
   * rate limit. Like Core, tries made while rate limited still count toward the lock.
   */
  pinAttemptsBeforeRateLimit: number | null = null;
  /** `Retry-After` of a rate-limited PIN try. */
  pinRetryAfterSeconds = 900;
  /**
   * The access cookie has expired and the browser no longer sends it: Core sees no token
   * (401 `not_authenticated`) until the session is refreshed.
   */
  accessExpired = false;

  users: FakeUser[] = [];
  profiles = new Map<string, FakeProfile[]>();
  session: { userId: string; sessionId: string; profileId: string | null } | null = null;
  /** The session was signed out elsewhere: its token is no longer valid. */
  sessionRevoked = false;
  /** Every request seen, as "METHOD /path". */
  readonly requests: string[] = [];
  /** The server name from the server's configuration (`FRAMEHALL_SERVER_NAME`). */
  configuredServerName: string = SERVER_INFO.server_name;
  /** Server settings: only the values an administrator set are stored, as in Core. */
  settings: {
    version: number;
    updatedAt: string;
    updatedBy: string | null;
    values: { server_name?: string; download_roles?: Role[] };
  } = { version: 1, updatedAt: NOW, updatedBy: null, values: {} };

  constructor(options: FakeCoreOptions = {}) {
    this.setupRequired = options.setupRequired ?? false;
    if (!this.setupRequired) {
      const anna = this.addUser({
        username: "anna",
        password: "a-long-test-passphrase",
        role: "superadmin",
      });
      const profiles = this.profilesOf(anna);
      profiles.push(this.makeProfile("Anna"));
      if (options.signedIn ?? true) {
        this.signIn(anna);
        if (options.profileSelected ?? true) this.activeProfile = profiles[0]?.id ?? null;
      }
    }
  }

  addUser(init: Partial<FakeUser> & { username: string; password: string }): FakeUser {
    const user: FakeUser = {
      id: id("1"),
      role: "user",
      passwordChangeRequired: false,
      disabled: false,
      ...init,
    };
    this.users.push(user);
    this.profiles.set(user.id, []);
    return user;
  }

  makeProfile(displayName: string, extra: Partial<FakeProfile> = {}): FakeProfile {
    return {
      id: id("2"),
      displayName,
      isChild: false,
      pin: null,
      locked: false,
      wrongPins: 0,
      ...extra,
    };
  }

  profilesOf(user: FakeUser): FakeProfile[] {
    let profiles = this.profiles.get(user.id);
    if (!profiles) {
      profiles = [];
      this.profiles.set(user.id, profiles);
    }
    return profiles;
  }

  get currentUser(): FakeUser | undefined {
    return this.users.find((user) => user.id === this.session?.userId);
  }

  get activeProfile(): string | null {
    return this.session?.profileId ?? null;
  }

  set activeProfile(profileId: string | null) {
    if (this.session) this.session.profileId = profileId;
  }

  signIn(user: FakeUser) {
    this.sessionRevoked = false;
    this.accessExpired = false;
    this.session = { userId: user.id, sessionId: id("3"), profileId: null };
  }

  /** Answers one request like Core would. Rejects (like fetch) when unreachable. */
  async handle(request: Request): Promise<Response> {
    if (request.signal.aborted) throw new DOMException("The operation was aborted.", "AbortError");
    const path = new URL(request.url).pathname;
    const key = `${request.method} ${path}`;
    this.requests.push(key);
    if (this.state === "unreachable") throw new TypeError("Failed to fetch");
    const body = await readBody(request);

    switch (key) {
      case "GET /api/v1/system/info":
        return json({ ...SERVER_INFO, server_name: this.settingsValues().server_name });
      case "GET /health/ready": {
        const ready = this.state === "healthy";
        return json(
          {
            status: ready ? "ready" : "not_ready",
            checks: ready ? ALL_OK : { ...ALL_OK, ...this.failingChecks },
          },
          ready ? 200 : 503,
        );
      }
      case "GET /api/v1/setup":
        return json({ setup_required: this.setupRequired });
      case "POST /api/v1/setup":
        return this.setup(body);
      case "POST /api/v1/auth/login":
        return this.login(body);
      case "POST /api/v1/auth/refresh":
        return this.refresh();
    }

    if (this.sessionRevoked) return problem(401, "invalid_token");
    const user = this.currentUser;
    if (!user || this.accessExpired) return problem(401, "not_authenticated");

    switch (key) {
      case "GET /api/v1/auth/me":
        return json(this.me(user));
      case "POST /api/v1/auth/logout":
        this.session = null;
        return new Response(null, { status: 204, headers: { "Set-Cookie": CLEAR_CSRF_COOKIE } });
      case "POST /api/v1/auth/password":
        return this.changePassword(user, body);
    }
    if (user.passwordChangeRequired) return problem(403, "password_change_required");

    if (key === "POST /api/v1/auth/reauthenticate") {
      if (body.password !== user.password) return problem(403, "invalid_current_password");
      for (const profile of this.profilesOf(user)) {
        profile.locked = false;
        profile.wrongPins = 0;
      }
      return new Response(null, { status: 204 });
    }
    if (key === "GET /api/v1/profiles") {
      return json({
        items: this.profilesOf(user).map((p) => this.profileOut(user, p)),
        next_cursor: null,
      });
    }
    const select = /^POST \/api\/v1\/profiles\/([^/]+)\/select$/.exec(key);
    if (select?.[1]) return this.selectProfile(user, select[1], body);

    if (key === "GET /api/v1/settings" || key === "PATCH /api/v1/settings") {
      if (user.role !== "superadmin" && user.role !== "admin") {
        return problem(403, "permission_denied");
      }
      return key === "GET /api/v1/settings"
        ? json(this.settingsOut())
        : this.changeSettings(user, body);
    }

    return problem(404, "not_found");
  }

  private setup(body: Record<string, unknown>): Response {
    if (!this.setupRequired) return problem(409, "setup_completed");
    if (body.setup_token !== this.setupToken) return problem(403, "invalid_setup_token");
    const password = text(body.password);
    if (password.length < 15) {
      return problem(422, "weak_password", {
        detail: "Administrator passwords need at least 15 characters.",
      });
    }
    const user = this.addUser({
      username: text(body.username).toLowerCase(),
      password,
      role: "superadmin",
    });
    const displayName = typeof body.display_name === "string" ? body.display_name : user.username;
    this.profilesOf(user).push(this.makeProfile(displayName));
    this.setupRequired = false;
    this.signIn(user);
    return json(this.token(user), 201, { "Set-Cookie": CSRF_COOKIE });
  }

  private login(body: Record<string, unknown>): Response {
    const username = text(body.username).toLowerCase();
    const user = this.users.find((candidate) => candidate.username === username);
    if (!user || user.password !== body.password) return problem(401, "invalid_credentials");
    if (user.disabled) return problem(403, "account_disabled");
    this.signIn(user);
    return json(this.token(user), 200, { "Set-Cookie": CSRF_COOKIE });
  }

  private refresh(): Response {
    const user = this.currentUser;
    if (!user || this.sessionRevoked) {
      return problem(401, "invalid_refresh_token", {}, { "Set-Cookie": CLEAR_CSRF_COOKIE });
    }
    this.accessExpired = false;
    return json(this.token(user), 200, { "Set-Cookie": CSRF_COOKIE });
  }

  private changePassword(user: FakeUser, body: Record<string, unknown>): Response {
    if (body.current_password !== user.password) return problem(403, "invalid_current_password");
    const next = text(body.new_password);
    if (next.length < 12 || next === user.password) {
      return problem(422, "weak_password", { detail: "Use at least 12 characters." });
    }
    user.password = next;
    user.passwordChangeRequired = false;
    return new Response(null, { status: 204 });
  }

  private selectProfile(
    user: FakeUser,
    profileId: string,
    body: Record<string, unknown>,
  ): Response {
    const profile = this.profilesOf(user).find((candidate) => candidate.id === profileId);
    if (!profile) return problem(404, "profile_not_found");
    if (profile.locked) return problem(423, "profile_locked");
    if (profile.pin && this.activeProfile !== profile.id) {
      if (typeof body.pin !== "string" || body.pin === "") return problem(403, "pin_required");
      const rateLimited =
        this.pinAttemptsBeforeRateLimit !== null &&
        profile.wrongPins >= this.pinAttemptsBeforeRateLimit;
      if (rateLimited || body.pin !== profile.pin) {
        profile.wrongPins += 1;
        if (profile.wrongPins >= this.pinAttemptsBeforeLock) {
          profile.locked = true;
          return problem(423, "profile_locked");
        }
        if (rateLimited) {
          return problem(
            429,
            "rate_limited",
            {},
            {
              "Retry-After": String(this.pinRetryAfterSeconds),
            },
          );
        }
        return problem(403, "invalid_pin");
      }
    }
    profile.wrongPins = 0;
    this.activeProfile = profile.id;
    return json(this.profileOut(user, profile));
  }

  /** The settings in effect: stored values over the defaults. */
  settingsValues(): { server_name: string; download_roles: Role[] } {
    return {
      server_name: this.settings.values.server_name ?? this.configuredServerName,
      download_roles: this.settings.values.download_roles ?? [...ROLES],
    };
  }

  private settingsOut() {
    return {
      version: this.settings.version,
      updated_at: this.settings.updatedAt,
      updated_by: this.settings.updatedBy,
      settings: this.settingsValues(),
      defaults: { server_name: this.configuredServerName, download_roles: [...ROLES] },
      customised: Object.keys(this.settings.values).sort(),
    };
  }

  /** Someone else changes the settings (another administrator, in another tab). */
  changeSettingsElsewhere(values: { server_name?: string; download_roles?: Role[] }) {
    this.settings.values = { ...this.settings.values, ...values };
    this.settings.version += 1;
  }

  private changeSettings(user: FakeUser, body: Record<string, unknown>): Response {
    const changes = body.settings;
    if (typeof body.version !== "number" || typeof changes !== "object" || changes === null) {
      return problem(422, "validation_error", { errors: [] });
    }
    if (body.version !== this.settings.version) {
      return problem(409, "settings_version_conflict", { version: this.settings.version });
    }
    const next = { ...this.settings.values };
    for (const [name, value] of Object.entries(changes)) {
      if (name === "server_name") {
        if (value === null) {
          delete next.server_name;
          continue;
        }
        const collapsed = text(value).trim().replace(/\s+/g, " ");
        if (collapsed.length < 1 || collapsed.length > 100) {
          return problem(422, "validation_error", {
            errors: [
              {
                field: "body.settings.server_name",
                message: "Use 1 to 100 characters.",
                type: "value_error",
              },
            ],
          });
        }
        next.server_name = collapsed;
      } else if (name === "download_roles") {
        if (value === null) {
          delete next.download_roles;
          continue;
        }
        const roles = Array.isArray(value) ? value : [];
        next.download_roles = ROLES.filter((role) => roles.includes(role));
      } else {
        return problem(422, "validation_error", { errors: [] });
      }
    }
    const before = JSON.stringify(this.settingsValues());
    const customisedBefore = Object.keys(this.settings.values).sort().join();
    this.settings.values = next;
    const changed =
      JSON.stringify(this.settingsValues()) !== before ||
      Object.keys(next).sort().join() !== customisedBefore;
    if (changed) {
      this.settings.version += 1;
      this.settings.updatedAt = LATER;
      this.settings.updatedBy = user.id;
    }
    return json(this.settingsOut());
  }

  private me(user: FakeUser) {
    return {
      user: {
        id: user.id,
        username: user.username,
        role: user.role,
        password_change_required: user.passwordChangeRequired,
      },
      session: {
        id: this.session?.sessionId ?? "",
        device_name: "Studio on Chrome, Linux",
        platform: "web",
        client_version: "0.1.0",
        ip_address: "192.0.2.10",
        profile_id: this.activeProfile,
        created_at: NOW,
        last_seen_at: NOW,
        refresh_expires_at: LATER,
        expires_at: LATER,
        current: true,
      },
    };
  }

  private token(user: FakeUser) {
    return {
      token_type: "Bearer",
      access_token: null,
      access_expires_at: NOW,
      refresh_token: null,
      refresh_expires_at: LATER,
      csrf_token: "fhc_test",
      ...this.me(user),
    };
  }

  private profileOut(user: FakeUser, profile: FakeProfile) {
    return {
      id: profile.id,
      user_id: user.id,
      display_name: profile.displayName,
      is_child: profile.isChild,
      max_age_rating: profile.isChild ? 6 : null,
      language: null,
      has_pin: profile.pin !== null,
      pin_locked: profile.locked,
      active: this.activeProfile === profile.id,
      created_at: NOW,
      updated_at: NOW,
    };
  }
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

async function readBody(request: Request): Promise<Record<string, unknown>> {
  const text = await request.text();
  if (!text) return {};
  try {
    const parsed: unknown = JSON.parse(text);
    return typeof parsed === "object" && parsed !== null ? (parsed as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}
