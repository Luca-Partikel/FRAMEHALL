import { type Role } from "../../api/permissions";

/** The roles a session with `role` may give (only an owner gives owner and administrator). */
export function assignableRoles(role: Role): Role[] {
  if (role === "superadmin") return ["superadmin", "admin", "user", "child"];
  if (role === "admin") return ["user", "child"];
  return [];
}

/** Whether a session with `role` may change an account with `target` (docs/API.md). */
export function canManageRole(role: Role, target: Role): boolean {
  if (role === "superadmin") return true;
  return role === "admin" && (target === "user" || target === "child");
}

/** Owner and administrator accounts need longer passwords. */
export function passwordMinimum(role: Role): number {
  return role === "superadmin" || role === "admin" ? 15 : 12;
}
