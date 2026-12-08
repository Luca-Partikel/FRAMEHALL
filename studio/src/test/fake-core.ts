/**
 * A stateful stand-in for FRAMEHALL Core's public, setup, authentication, account, session,
 * profile and server settings endpoints, following docs/API.md. Unit tests install it as `fetch`; Playwright tests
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
  /** Set for child profiles; `null` is no limit. */
  maxAgeRating: number | null;
  pin: string | null;
  locked: boolean;
  wrongPins: number;
  /** The picture's version, or `null` without a picture. */
  avatarVersion: number | null;
}

/** A signed-in device of an account other than the session this fake serves. */
export interface FakeSession {
  id: string;
  userId: string;
  deviceName: string;
  platform: "web" | "ios" | "ipados" | "tvos" | "other";
  ipAddress: string | null;
  lastSeenAt: string;
}

/** The smallest valid JPEG header Core's sniffing looks for. */
const JPEG_MAGIC = [0xff, 0xd8, 0xff];
const PNG_MAGIC = [0x89, 0x50, 0x4e, 0x47];
const AVATAR_MAX_BYTES = 10 * 1024 * 1024;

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
  /** Other signed-in devices, of any account. */
  sessions: FakeSession[] = [];
  /**
   * Whether the password was entered in this session within the last 10 minutes (sign-in,
   * setup, password change or re-authentication). Tests set it to `false` to see the prompt.
   */
  recentPassword = false;
  /** Profile pictures cannot be processed on this machine (`503`). */
  avatarsUnavailable = false;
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
    const isChild = extra.isChild ?? false;
    return {
      id: id("2"),
      displayName,
      isChild,
      maxAgeRating: isChild ? 6 : null,
      pin: null,
      locked: false,
      wrongPins: 0,
      avatarVersion: null,
      ...extra,
    };
  }

  /** Adds a signed-in device for `user`. */
  addSession(user: FakeUser, init: Partial<FakeSession> = {}): FakeSession {
    const session: FakeSession = {
      id: id("3"),
      userId: user.id,
      deviceName: "Apple TV",
      platform: "tvos",
      ipAddress: "192.0.2.20",
      lastSeenAt: NOW,
      ...init,
    };
    this.sessions.push(session);
    return session;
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
    this.recentPassword = true;
    this.session = { userId: user.id, sessionId: id("3"), profileId: null };
  }

  /** Answers one request like Core would. Rejects (like fetch) when unreachable. */
  async handle(request: Request): Promise<Response> {
    if (request.signal.aborted) throw new DOMException("The operation was aborted.", "AbortError");
    const path = new URL(request.url).pathname;
    const key = `${request.method} ${path}`;
    this.requests.push(key);
    if (this.state === "unreachable") throw new TypeError("Failed to fetch");
    const raw = new Uint8Array(await request.arrayBuffer());
    const body = parseBody(raw);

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
      this.recentPassword = true;
      for (const profile of this.profilesOf(user)) {
        profile.locked = false;
        profile.wrongPins = 0;
      }
      return new Response(null, { status: 204 });
    }
    if (key === "GET /api/v1/auth/sessions") {
      return json({ items: this.sessionsOf(user), next_cursor: null });
    }
    const ownSession = /^DELETE \/api\/v1\/auth\/sessions\/([^/]+)$/.exec(key);
    if (ownSession?.[1]) return this.endSession(user, ownSession[1]);
    if (key === "GET /api/v1/profiles") {
      return json({
        items: this.profilesOf(user).map((p) => this.profileOut(user, p)),
        next_cursor: null,
      });
    }
    const select = /^POST \/api\/v1\/profiles\/([^/]+)\/select$/.exec(key);
    if (select?.[1]) return this.selectProfile(user, select[1], body);

    const avatar = /^GET \/api\/v1\/profiles\/([^/]+)\/avatar$/.exec(key);
    if (avatar?.[1]) return this.avatarImage(user, avatar[1]);

    // Everything below needs a permission: none applies while a child profile is active.
    if (this.childProfileActive(user)) return problem(403, "child_profile_active");

    const accountResponse = this.accounts(user, request, path, body, raw);
    if (accountResponse) return accountResponse;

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
      max_age_rating: profile.maxAgeRating,
      language: null,
      has_pin: profile.pin !== null,
      pin_locked: profile.locked,
      active: this.activeProfile === profile.id,
      avatar:
        profile.avatarVersion === null
          ? null
          : `/api/v1/profiles/${profile.id}/avatar?v=${String(profile.avatarVersion)}`,
      created_at: NOW,
      updated_at: NOW,
    };
  }

  private childProfileActive(user: FakeUser): boolean {
    const active = this.profilesOf(user).find((profile) => profile.id === this.activeProfile);
    return active?.isChild ?? false;
  }

  /** Whether `actor` has authority over `target` (docs/API.md, roles and permissions). */
  private canManage(actor: FakeUser, target: FakeUser): boolean {
    if (actor.role === "superadmin") return true;
    return actor.role === "admin" && (target.role === "user" || target.role === "child");
  }

  private isAdmin(user: FakeUser): boolean {
    return user.role === "superadmin" || user.role === "admin";
  }

  private userOut(user: FakeUser) {
    return {
      id: user.id,
      username: user.username,
      role: user.role,
      disabled: user.disabled,
      disabled_at: user.disabled ? NOW : null,
      password_change_required: user.passwordChangeRequired,
      last_login_at: user.id === this.session?.userId ? NOW : null,
      created_at: NOW,
      updated_at: NOW,
    };
  }

  private sessionsOf(user: FakeUser) {
    const own = this.session?.userId === user.id ? [this.me(user).session] : [];
    const others = this.sessions
      .filter((session) => session.userId === user.id)
      .map((session) => ({
        id: session.id,
        device_name: session.deviceName,
        platform: session.platform,
        client_version: "1.0",
        ip_address: session.ipAddress,
        profile_id: null,
        created_at: NOW,
        last_seen_at: session.lastSeenAt,
        refresh_expires_at: LATER,
        expires_at: LATER,
        current: false,
      }));
    return [...own, ...others];
  }

  private endSession(user: FakeUser, sessionId: string): Response {
    if (sessionId === this.session?.sessionId && this.session.userId === user.id) {
      this.session = null;
      return new Response(null, { status: 204, headers: { "Set-Cookie": CLEAR_CSRF_COOKIE } });
    }
    const index = this.sessions.findIndex((s) => s.id === sessionId && s.userId === user.id);
    if (index === -1) return problem(404, "session_not_found");
    this.sessions.splice(index, 1);
    return new Response(null, { status: 204 });
  }

  /** Finds a profile the caller may change, or the problem Core answers. */
  private managedProfile(
    actor: FakeUser,
    profileId: string,
  ): { owner: FakeUser; profile: FakeProfile } | Response {
    for (const owner of this.users) {
      const profile = this.profilesOf(owner).find((candidate) => candidate.id === profileId);
      if (!profile) continue;
      if (owner.id === actor.id) {
        if (actor.role === "child") return problem(403, "permission_denied");
        return { owner, profile };
      }
      if (!this.isAdmin(actor)) return problem(404, "profile_not_found");
      if (!this.canManage(actor, owner)) return problem(403, "cannot_manage_user");
      return { owner, profile };
    }
    return problem(404, "profile_not_found");
  }

  private profileChanges(
    actor: FakeUser,
    owner: FakeUser,
    profile: FakeProfile,
    body: Record<string, unknown>,
  ): Response | undefined {
    if ("display_name" in body && body.display_name !== null) {
      const name = text(body.display_name).trim();
      if (name.length < 1 || name.length > 50) {
        return problem(422, "validation_error", {
          errors: [{ field: "body.display_name", message: "Use 1 to 50 characters." }],
        });
      }
      const taken = this.profilesOf(owner).some(
        (other) =>
          other.id !== profile.id && other.displayName.toLowerCase() === name.toLowerCase(),
      );
      if (taken) return problem(409, "profile_name_taken");
      profile.displayName = name;
    }
    const restricting = "is_child" in body || "max_age_rating" in body;
    if (restricting) {
      if (!this.isAdmin(actor)) return problem(403, "permission_denied");
      const isChild =
        owner.role === "child"
          ? true
          : typeof body.is_child === "boolean"
            ? body.is_child
            : profile.isChild;
      const rating =
        "max_age_rating" in body
          ? typeof body.max_age_rating === "number"
            ? body.max_age_rating
            : null
          : profile.maxAgeRating;
      if (isChild && rating === null) return problem(422, "invalid_restriction");
      profile.isChild = isChild;
      profile.maxAgeRating = rating;
    }
    return undefined;
  }

  /** Accounts, their sessions and profiles, PINs and pictures. Undefined: not one of these. */
  private accounts(
    actor: FakeUser,
    request: Request,
    path: string,
    body: Record<string, unknown>,
    raw: Uint8Array,
  ): Response | undefined {
    const method = request.method;
    const segments = path.replace(/^\/api\/v1\//, "").split("/");
    const [area, targetId, sub, subId] = segments;

    if (area === "profiles") {
      if (method === "POST" && targetId === undefined) {
        if (actor.role === "child") return problem(403, "permission_denied");
        return this.createProfile(actor, actor, body);
      }
      if (!targetId || (sub !== undefined && sub !== "pin" && sub !== "avatar")) return undefined;
      const found = this.managedProfile(actor, targetId);
      if (found instanceof Response) return found;
      const { owner, profile } = found;
      if (sub === undefined && method === "PATCH") {
        const failed = this.profileChanges(actor, owner, profile, body);
        return failed ?? json(this.profileOut(owner, profile));
      }
      if (sub === undefined && method === "DELETE") {
        const profiles = this.profilesOf(owner);
        if (profiles.length === 1) return problem(409, "last_profile");
        profiles.splice(profiles.indexOf(profile), 1);
        if (this.activeProfile === profile.id) this.activeProfile = null;
        return new Response(null, { status: 204 });
      }
      if (sub === "pin") {
        if (!this.recentPassword) return problem(403, "reauthentication_required");
        if (method === "DELETE") {
          profile.pin = null;
          profile.locked = false;
          return new Response(null, { status: 204 });
        }
        const pin = text(body.pin);
        if (!/^[0-9]{4}$/.test(pin)) return problem(422, "validation_error", { errors: [] });
        const digits = [0, 1, 2, 3].map((index) => Number(pin.charAt(index)));
        const steps = digits.slice(1).map((digit, index) => digit - (digits[index] ?? digit));
        const repeated = steps.every((step) => step === 0);
        const run = steps.every((step) => step === 1) || steps.every((step) => step === -1);
        if (repeated || run) return problem(422, "weak_pin");
        profile.pin = pin;
        profile.locked = false;
        profile.wrongPins = 0;
        return new Response(null, { status: 204 });
      }
      if (sub === "avatar") {
        if (method === "DELETE") {
          profile.avatarVersion = null;
          return new Response(null, { status: 204 });
        }
        if (method !== "PUT") return undefined;
        return this.setAvatar(owner, profile, request.headers.get("Content-Type") ?? "", raw);
      }
      return undefined;
    }

    if (area !== "users") return undefined;
    if (!this.isAdmin(actor)) return problem(403, "permission_denied");

    if (targetId === undefined) {
      if (method === "GET") {
        return json({ items: this.users.map((user) => this.userOut(user)), next_cursor: null });
      }
      if (method === "POST") return this.createUser(actor, body);
      return undefined;
    }

    const target = this.users.find((user) => user.id === targetId);
    if (!target) return problem(404, "user_not_found");

    if (sub === undefined) {
      if (method === "GET") return json(this.userOut(target));
      if (!this.canManage(actor, target)) return problem(403, "cannot_manage_user");
      if (method === "DELETE") {
        if (target.id === actor.id) return problem(409, "cannot_delete_self");
        this.users.splice(this.users.indexOf(target), 1);
        this.profiles.delete(target.id);
        this.sessions = this.sessions.filter((session) => session.userId !== target.id);
        return new Response(null, { status: 204 });
      }
      if (method === "PATCH") return this.updateUser(actor, target, body);
      return undefined;
    }

    if (!this.canManage(actor, target)) return problem(403, "cannot_manage_user");
    if (sub === "sessions") {
      if (method === "GET" && subId === undefined) {
        return json({ items: this.sessionsOf(target), next_cursor: null });
      }
      if (method === "DELETE" && subId) return this.endSession(target, subId);
    }
    if (sub === "profiles" && subId === undefined) {
      if (method === "GET") {
        return json({
          items: this.profilesOf(target).map((profile) => this.profileOut(target, profile)),
          next_cursor: null,
        });
      }
      if (method === "POST") return this.createProfile(actor, target, body);
    }
    return undefined;
  }

  private createProfile(actor: FakeUser, owner: FakeUser, body: Record<string, unknown>): Response {
    const profiles = this.profilesOf(owner);
    if (profiles.length >= 20) return problem(409, "too_many_profiles");
    const profile = this.makeProfile("", { isChild: owner.role === "child" });
    if (owner.role === "child") profile.maxAgeRating = 0;
    const failed = this.profileChanges(actor, owner, profile, body);
    if (failed) return failed;
    if (!profile.displayName) {
      return problem(422, "validation_error", {
        errors: [{ field: "body.display_name", message: "Field required" }],
      });
    }
    profiles.push(profile);
    return json(this.profileOut(owner, profile), 201);
  }

  private setAvatar(
    owner: FakeUser,
    profile: FakeProfile,
    type: string,
    bytes: Uint8Array,
  ): Response {
    if (this.avatarsUnavailable) return problem(503, "avatar_processing_unavailable");
    if (bytes.byteLength > AVATAR_MAX_BYTES) return problem(413, "avatar_too_large");
    const magic = type === "image/png" ? PNG_MAGIC : type === "image/jpeg" ? JPEG_MAGIC : null;
    if (!magic && type !== "image/webp") return problem(415, "avatar_type_unsupported");
    if (magic && !magic.every((value, index) => bytes[index] === value)) {
      return problem(415, "avatar_type_unsupported");
    }
    if (bytes.byteLength < 8) return problem(422, "invalid_avatar");
    profile.avatarVersion = (profile.avatarVersion ?? 0) + 1;
    return json(this.profileOut(owner, profile));
  }

  private avatarImage(user: FakeUser, profileId: string): Response {
    const owner = this.users.find((candidate) =>
      this.profilesOf(candidate).some((profile) => profile.id === profileId),
    );
    const profile = owner && this.profilesOf(owner).find((p) => p.id === profileId);
    if (!owner || !profile) return problem(404, "profile_not_found");
    if (owner.id !== user.id && !this.canManage(user, owner)) {
      return problem(403, "cannot_manage_user");
    }
    if (profile.avatarVersion === null) return problem(404, "avatar_not_found");
    return new Response(new Uint8Array(TINY_JPEG), { headers: { "Content-Type": "image/jpeg" } });
  }

  private createUser(actor: FakeUser, body: Record<string, unknown>): Response {
    const role = (typeof body.role === "string" ? body.role : "user") as Role;
    if (!ROLES.includes(role)) return problem(422, "validation_error", { errors: [] });
    const privileged = role === "superadmin" || role === "admin";
    if (privileged && actor.role !== "superadmin") return problem(403, "role_not_assignable");
    if (privileged && !this.recentPassword) return problem(403, "reauthentication_required");
    const username = text(body.username).toLowerCase();
    if (!/^[\p{L}\p{N}._-]{3,32}$/u.test(username)) {
      return problem(422, "validation_error", {
        errors: [
          { field: "body.username", message: "Use 3 to 32 letters, digits, '.', '_' or '-'." },
        ],
      });
    }
    if (this.users.some((user) => user.username === username)) {
      return problem(409, "username_taken");
    }
    const password = text(body.password);
    if (password.length < (privileged ? 15 : 12)) {
      return problem(422, "weak_password", {
        detail: `Use at least ${privileged ? "15" : "12"} characters.`,
      });
    }
    const user = this.addUser({ username, password, role, passwordChangeRequired: true });
    const displayName = typeof body.display_name === "string" ? body.display_name : username;
    const profile = this.makeProfile(displayName, { isChild: role === "child" });
    if (role === "child") profile.maxAgeRating = 0;
    this.profilesOf(user).push(profile);
    return json(this.userOut(user), 201);
  }

  private updateUser(actor: FakeUser, target: FakeUser, body: Record<string, unknown>): Response {
    const role = typeof body.role === "string" ? (body.role as Role) : undefined;
    const activeSuperadmins = this.users.filter(
      (user) => user.role === "superadmin" && !user.disabled,
    );
    if (role !== undefined && role !== target.role) {
      const privileged = role === "superadmin" || role === "admin";
      if (privileged && actor.role !== "superadmin") return problem(403, "role_not_assignable");
      if (privileged && !this.recentPassword) return problem(403, "reauthentication_required");
      if (target.role === "superadmin" && activeSuperadmins.length === 1 && !target.disabled) {
        return problem(409, "last_superadmin");
      }
    }
    const targetPrivileged = target.role === "superadmin" || target.role === "admin";
    if (typeof body.disabled === "boolean" && body.disabled !== target.disabled) {
      if (target.id === actor.id) return problem(409, "own_account");
      if (!body.disabled && targetPrivileged && !this.recentPassword) {
        return problem(403, "reauthentication_required");
      }
      if (body.disabled && target.role === "superadmin" && activeSuperadmins.length === 1) {
        return problem(409, "last_superadmin");
      }
    }
    if (typeof body.password === "string") {
      if (target.id === actor.id) return problem(409, "own_account");
      if (targetPrivileged && !this.recentPassword)
        return problem(403, "reauthentication_required");
      if (body.password.length < (targetPrivileged ? 15 : 12)) {
        return problem(422, "weak_password", { detail: "Use more characters." });
      }
    }
    if (role !== undefined) {
      target.role = role;
      if (role === "child") {
        for (const profile of this.profilesOf(target)) {
          profile.isChild = true;
          profile.maxAgeRating ??= 0;
        }
      }
    }
    if (typeof body.disabled === "boolean") {
      target.disabled = body.disabled;
      if (body.disabled) this.sessions = this.sessions.filter((s) => s.userId !== target.id);
    }
    if (typeof body.password === "string") {
      target.password = body.password;
      target.passwordChangeRequired = true;
      this.sessions = this.sessions.filter((s) => s.userId !== target.id);
    }
    return json(this.userOut(target));
  }
}

/** A 1 x 1 JPEG, served as every profile picture. */
const TINY_JPEG = [
  0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46, 0x00, 0x01, 0x01, 0x00, 0x00, 0x01,
  0x00, 0x01, 0x00, 0x00, 0xff, 0xdb, 0x00, 0x43, 0x00, 0x08, 0x06, 0x06, 0x07, 0x06, 0x05, 0x08,
  0x07, 0x07, 0x07, 0x09, 0x09, 0x08, 0x0a, 0x0c, 0x14, 0x0d, 0x0c, 0x0b, 0x0b, 0x0c, 0x19, 0x12,
  0x13, 0x0f, 0x14, 0x1d, 0x1a, 0x1f, 0x1e, 0x1d, 0x1a, 0x1c, 0x1c, 0x20, 0x24, 0x2e, 0x27, 0x20,
  0x22, 0x2c, 0x23, 0x1c, 0x1c, 0x28, 0x37, 0x29, 0x2c, 0x30, 0x31, 0x34, 0x34, 0x34, 0x1f, 0x27,
  0x39, 0x3d, 0x38, 0x32, 0x3c, 0x2e, 0x33, 0x34, 0x32, 0xff, 0xc0, 0x00, 0x0b, 0x08, 0x00, 0x01,
  0x00, 0x01, 0x01, 0x01, 0x11, 0x00, 0xff, 0xc4, 0x00, 0x14, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00,
  0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x09, 0xff, 0xc4,
  0x00, 0x14, 0x10, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
  0x00, 0x00, 0x00, 0x00, 0xff, 0xda, 0x00, 0x08, 0x01, 0x01, 0x00, 0x00, 0x3f, 0x00, 0x2a, 0x9f,
  0xff, 0xd9,
];

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** The JSON object of a request body, or an empty one (no body, or a picture upload). */
function parseBody(raw: Uint8Array): Record<string, unknown> {
  if (raw.byteLength === 0) return {};
  try {
    const parsed: unknown = JSON.parse(new TextDecoder().decode(raw));
    return typeof parsed === "object" && parsed !== null ? (parsed as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}
