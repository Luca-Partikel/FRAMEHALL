import { useTranslation } from "react-i18next";

import { useFormat } from "../i18n/format";
import { cx } from "./cx";

export interface WatchProgressProps {
  /** Progress from 0 to 1. Values outside the range are clamped. */
  value: number;
  className?: string;
}

/** Thin playback-progress bar for artwork. Its text alternative is read with the card. */
export function WatchProgress({ value, className }: WatchProgressProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const share = Math.min(1, Math.max(0, value));
  const percent = Math.round(share * 100);
  return (
    <div className={cx("h-1 overflow-hidden rounded-full bg-scrim", className)}>
      <div className="h-full rounded-full bg-accent" style={{ width: `${percent}%` }} />
      <span className="sr-only">{t("fields.watched", { percent: format.percent(share) })}</span>
    </div>
  );
}
