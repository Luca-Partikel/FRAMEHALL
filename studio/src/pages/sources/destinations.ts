import type { Destination } from "../../api/sources";
import { i18n } from "../../i18n";

/** How a destination is named: the downloads folder, or the library an import root feeds. */
export function destinationName(destination: Destination): string {
  return destination.kind === "downloads"
    ? i18n.t("sources.destinations.downloads")
    : i18n.t("sources.destinations.library", { library: destination.library_name ?? "" });
}

/**
 * The `destination` to send for a chosen path. Core takes the downloads folder only as
 * `null` ("left out") and refuses its path; every other destination goes by its path.
 */
export function requestedDestination(
  destinations: readonly Destination[] | undefined,
  path: string | null,
): string | null {
  const chosen = destinations?.find((destination) => destination.path === path);
  return chosen?.kind === "downloads" ? null : path;
}
