import type { Provider } from "../../api/sources";
import { i18n } from "../../i18n";

/**
 * Core describes its providers in English. Studio carries its own text for the built-in
 * ones, in every language, and shows Core's words only for providers it does not know.
 */
const LIMITATIONS = {
  "direct-url": [
    "sources.providerText.direct-url.l1",
    "sources.providerText.direct-url.l2",
    "sources.providerText.direct-url.l3",
  ],
  "local-directory": [
    "sources.providerText.local-directory.l1",
    "sources.providerText.local-directory.l2",
    "sources.providerText.local-directory.l3",
    "sources.providerText.local-directory.l4",
  ],
  mediathekview: [
    "sources.providerText.mediathekview.l1",
    "sources.providerText.mediathekview.l2",
    "sources.providerText.mediathekview.l3",
    "sources.providerText.mediathekview.l4",
  ],
  youtube: [
    "sources.providerText.youtube.l1",
    "sources.providerText.youtube.l2",
    "sources.providerText.youtube.l3",
    "sources.providerText.youtube.l4",
  ],
} as const;

type KnownProvider = keyof typeof LIMITATIONS;

function isKnown(id: string): id is KnownProvider {
  return Object.hasOwn(LIMITATIONS, id);
}

export function providerDescription(provider: Provider): string {
  return isKnown(provider.id)
    ? i18n.t(`sources.providerText.${provider.id}.description`)
    : provider.description;
}

export function providerLimitations(provider: Provider): string[] {
  if (!isKnown(provider.id)) return provider.limitations;
  return LIMITATIONS[provider.id].map((key) => i18n.t(key));
}
