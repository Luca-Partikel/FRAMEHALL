import { ApiProblem, describeError, type ProblemMessage } from "../../api/problem";
import type { DownloadReason, Provider } from "../../api/sources";
import { i18n } from "../../i18n";

/** Source Manager codes with a sentence of their own (docs/sources/API.md). */
export const SOURCE_CODES = [
  "url_rejected",
  "no_provider_for_url",
  "url_of_another_provider",
  "wrong_kind_of_url",
  "unknown_provider",
  "provider_disabled",
  "capability_not_supported",
  "too_many_lookups",
  "refresh_too_soon",
  "lookup_not_usable",
  "task_not_found",
  "download_not_permitted",
  "invalid_download_state",
  "download_exists",
  "download_not_found",
  "invalid_destination",
  "invalid_provider_config",
  "secret_storage_unavailable",
  "private_copy_not_offered",
  "subscription_not_found",
  "subscription_item_not_found",
  "too_many_subscriptions",
  "check_too_soon",
  "invalid_filename_template",
  "item_unavailable",
  "item_not_found",
  "provider_not_ready",
  "timeout",
  "result_invalid",
  "result_too_large",
  "check_lost",
  "destination_no_library",
] as const;

type SourceCode = (typeof SOURCE_CODES)[number];

export function isSourceCode(code: string): code is SourceCode {
  return (SOURCE_CODES as readonly string[]).includes(code);
}

/**
 * The text for a code Core sends without a request failing: a lookup's or a check's error,
 * or why an item is unavailable or skipped (a `DownloadReason`).
 */
export function sourceCodeText(code: string): string {
  if (isSourceCode(code)) return i18n.t(`sources.errors.${code}`);
  if (isDownloadReason(code)) return i18n.t(`sources.reasons.${code}`);
  return i18n.t("sources.errors.unknown", { code });
}

/** Why a provider does not offer an item (`item_unavailable`), as the provider reports it. */
export const UNAVAILABLE_REASONS = [
  "sign_in_required",
  "private",
  "members_only",
  "age_restricted",
  "geo_blocked",
  "removed",
  "not_yet_available",
  "unsupported",
] as const;

export type UnavailableReason = (typeof UNAVAILABLE_REASONS)[number];

export function isUnavailableReason(reason: string | undefined): reason is UnavailableReason {
  return (UNAVAILABLE_REASONS as readonly (string | undefined)[]).includes(reason);
}

/** Why `provider` does not offer an item; "The provider" when it is not known. */
export function unavailableText(reason: UnavailableReason, provider: string | undefined): string {
  return i18n.t(`sources.unavailable.${reason}`, {
    provider: provider ?? i18n.t("sources.unavailable.someProvider"),
  });
}

/**
 * The reason of a failed lookup's error. Core adds it for `item_unavailable`; older Cores
 * send the code alone.
 */
export function taskErrorReason(error: { code: string } | null | undefined): string | undefined {
  if (!error || !("reason" in error)) return undefined;
  return typeof error.reason === "string" ? error.reason : undefined;
}

/** What a failed request was about, to name its provider. */
export interface ProblemSubject {
  /** Every provider, to find the one an answer names (`provider_id`). */
  providers?: readonly Provider[] | undefined;
  /** The provider the request was for, when the answer names none. */
  provider?: Provider | undefined;
}

/** What to tell people when a Source Manager request fails. */
export function sourceProblem(error: unknown, subject: ProblemSubject = {}): ProblemMessage {
  if (error instanceof ApiProblem && isSourceCode(error.code)) {
    const code = error.code;
    const provider =
      subject.providers?.find((entry) => entry.id === error.providerId) ?? subject.provider;
    if (code === "provider_disabled" && provider) {
      return {
        title: i18n.t("sources.find.disabled", { provider: provider.name }),
        description: "",
        code,
      };
    }
    if (code === "item_unavailable" && isUnavailableReason(error.reason)) {
      return { title: unavailableText(error.reason, provider?.name), description: "", code };
    }
    return { title: i18n.t(`sources.errors.${code}`), description: "", code };
  }
  return describeError(error);
}

const DOWNLOAD_REASONS: readonly DownloadReason[] = [
  "own_storage",
  "open_license",
  "rights_basis",
  "private_copy",
  "provider_offers_no_download",
  "drm_protected",
  "unavailable",
  "geo_blocked",
  "not_yet_available",
  "expired",
  "rights_basis_required",
  "private_copy_not_confirmed",
  "not_permitted_by_operator",
];

export function isDownloadReason(reason: string): reason is DownloadReason {
  return (DOWNLOAD_REASONS as readonly string[]).includes(reason);
}
