import { useTranslation } from "react-i18next";

import type { Provider, Subscription } from "../../api/sources";

/** Core's limit for a subscription's name. */
export const SUBSCRIPTION_NAME_MAX = 200;

type Kind = Subscription["kind"];

/** The kinds a provider can follow, by its capabilities. */
export function kindsOf(provider: Provider): Kind[] {
  const kinds: Kind[] = [];
  if (provider.capabilities.includes("list_playlist")) kinds.push("playlist");
  if (provider.capabilities.includes("list_channel")) kinds.push("channel");
  if (provider.capabilities.includes("search")) kinds.push("search");
  return kinds;
}

/** Providers a subscription can follow now. */
export function followable(providers: readonly Provider[]): Provider[] {
  return providers.filter(
    (p) => p.enabled && p.capabilities.includes("monitor") && kindsOf(p).length > 0,
  );
}

/** Whether downloads from the provider need a recorded rights basis. */
export function needsRightsBasis(provider: Provider | undefined): boolean {
  return Boolean(
    provider && provider.downloads.rights_bases.length > 0 && !provider.downloads.private_copy,
  );
}

export const INTERVALS = [60, 180, 360, 720, 1440, 10080] as const;
type Interval = (typeof INTERVALS)[number];
const INTERVAL_KEYS = {
  60: "sources.subscriptions.intervals.hour",
  180: "sources.subscriptions.intervals.hours3",
  360: "sources.subscriptions.intervals.hours6",
  720: "sources.subscriptions.intervals.hours12",
  1440: "sources.subscriptions.intervals.day",
  10080: "sources.subscriptions.intervals.week",
} as const;

export function isInterval(minutes: number): minutes is Interval {
  return (INTERVALS as readonly number[]).includes(minutes);
}

export function useIntervalText() {
  const { t } = useTranslation();
  return (minutes: number) =>
    isInterval(minutes)
      ? t(INTERVAL_KEYS[minutes])
      : t("sources.subscriptions.intervals.minutes", { count: minutes });
}
