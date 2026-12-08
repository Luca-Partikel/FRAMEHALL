import { ApiProblem, describeError, type ProblemMessage } from "../../api/problem";
import type { DownloadReason } from "../../api/sources";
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

/** What to tell people when a Source Manager request fails. */
export function sourceProblem(error: unknown): ProblemMessage {
  if (error instanceof ApiProblem && isSourceCode(error.code)) {
    return { title: i18n.t(`sources.errors.${error.code}`), description: "", code: error.code };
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
