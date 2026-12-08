import { useMe, useProfiles, type UserSummary } from "./auth";

export type Role = UserSummary["role"];

/** Core's permissions (docs/API.md, roles and permissions). */
export type Permission =
  | "users.read"
  | "users.manage"
  | "sessions.manage"
  | "profiles.manage"
  | "profiles.restrict"
  | "libraries.manage"
  | "settings.manage"
  | "audit.read"
  | "jobs.manage"
  | "sources.manage"
  | "sources.configure"
  /** Studio's own: seeing and signing out the account's devices (not with a child profile). */
  | "sessions.own";

const ADMIN: readonly Permission[] = [
  "sessions.own",
  "users.read",
  "users.manage",
  "sessions.manage",
  "profiles.manage",
  "profiles.restrict",
  "libraries.manage",
  "settings.manage",
  "jobs.manage",
  "sources.manage",
];

const BY_ROLE: Record<Role, readonly Permission[]> = {
  superadmin: [...ADMIN, "audit.read", "sources.configure"],
  admin: ADMIN,
  user: ["profiles.manage", "sessions.own"],
  child: ["sessions.own"],
};

/**
 * What an account may do. Core decides on every request; Studio uses this only to leave out
 * screens and controls that would be refused. While a child profile is active, nothing is
 * allowed but switching profiles.
 */
export function permissionsOf(role: Role, childProfileActive = false): ReadonlySet<Permission> {
  return new Set(childProfileActive ? [] : BY_ROLE[role]);
}

/**
 * The signed-in session's permissions, or `undefined` until the session and its profiles
 * are known.
 */
export function usePermissions(): ReadonlySet<Permission> | undefined {
  const me = useMe();
  const profiles = useProfiles({ enabled: Boolean(me.data) });
  const user = me.data?.user;
  const profileId = me.data?.session.profile_id;
  if (!user || !profiles.data) return undefined;
  const active = profiles.data.find((profile) => profile.id === profileId);
  return permissionsOf(user.role, active?.is_child ?? false);
}
