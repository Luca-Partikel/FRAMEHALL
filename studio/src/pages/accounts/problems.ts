import { i18n } from "../../i18n";
import { ApiProblem, coreText, describeError, type ProblemMessage } from "../../api/problem";

/** Account and profile codes with a sentence of their own (docs/API.md, error codes). */
const KNOWN = [
  "username_taken",
  "role_not_assignable",
  "cannot_manage_user",
  "last_superadmin",
  "own_account",
  "cannot_delete_self",
  "user_not_found",
  "session_not_found",
  "profile_not_found",
  "profile_name_taken",
  "too_many_profiles",
  "last_profile",
  "invalid_restriction",
  "weak_pin",
  "avatar_too_large",
  "avatar_type_unsupported",
  "invalid_avatar",
  "avatar_processing_unavailable",
] as const;

type KnownCode = (typeof KNOWN)[number];

function isKnown(code: string): code is KnownCode {
  return (KNOWN as readonly string[]).includes(code);
}

/**
 * What to tell people when an account, device or profile change fails. Codes Studio knows
 * get its own sentence; a weak password keeps Core's reason in English; anything else is
 * described like every other failure.
 */
export function accountProblem(error: unknown): ProblemMessage {
  const t = i18n.t;
  if (error instanceof ApiProblem) {
    if (isKnown(error.code)) {
      return {
        title: t(`accounts.errors.${error.code}`),
        description: "",
        code: error.code,
      };
    }
    if (error.code === "weak_password") {
      return {
        title: t("password.weak"),
        description: coreText(error.detail, ""),
        code: error.code,
      };
    }
  }
  return describeError(error);
}
