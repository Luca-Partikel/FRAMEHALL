import { useMemo } from "react";

import { useFormat } from "../../i18n/format";

/** Sizes and durations in the language Studio is shown in. */
export function useMediaFormat() {
  const format = useFormat();
  return useMemo(() => {
    const units = ["byte", "kilobyte", "megabyte", "gigabyte", "terabyte"] as const;
    const size = (bytes: number) => {
      let value = bytes;
      let unit = 0;
      while (value >= 1000 && unit < units.length - 1) {
        value /= 1000;
        unit += 1;
      }
      return new Intl.NumberFormat(format.locale, {
        style: "unit",
        unit: units[unit],
        unitDisplay: "short",
        maximumFractionDigits: unit < 2 ? 0 : 1,
      }).format(value);
    };
    const duration = (seconds: number) => {
      const minutes = Math.max(1, Math.round(seconds / 60));
      const hours = Math.floor(minutes / 60);
      const parts: string[] = [];
      if (hours > 0) {
        parts.push(
          new Intl.NumberFormat(format.locale, {
            style: "unit",
            unit: "hour",
            unitDisplay: "short",
          }).format(hours),
        );
      }
      if (minutes % 60 > 0 || hours === 0) {
        parts.push(
          new Intl.NumberFormat(format.locale, {
            style: "unit",
            unit: "minute",
            unitDisplay: "short",
          }).format(minutes % 60),
        );
      }
      return parts.join(" ");
    };
    return { ...format, size, duration };
  }, [format]);
}
