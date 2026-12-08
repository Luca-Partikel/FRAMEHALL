import type { Destination } from "../../api/sources";
import { i18n } from "../../i18n";

/** How a destination is named: the downloads folder, or the library an import root feeds. */
export function destinationName(destination: Destination): string {
  return destination.kind === "downloads"
    ? i18n.t("sources.destinations.downloads")
    : i18n.t("sources.destinations.library", { library: destination.library_name ?? "" });
}
