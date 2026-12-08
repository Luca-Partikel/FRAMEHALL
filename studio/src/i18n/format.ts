import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { formatLocale, type Language } from "./languages";

export interface Formatters {
  /** The BCP 47 locale used, such as "de-DE" or "en-GB". */
  locale: string;
  /** A clock time, such as "20:15" or "8:15 PM". */
  time: (value: Date | number) => string;
  /** A share from 0 to 1 as a whole percentage, such as "62 %" or "62%". */
  percent: (value: number) => string;
}

export function formatters(language: Language): Formatters {
  const locale = formatLocale(language);
  const time = new Intl.DateTimeFormat(locale, { timeStyle: "short" });
  const percent = new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 0 });
  return {
    locale,
    time: (value) => time.format(value),
    percent: (value) => percent.format(value),
  };
}

/** Dates, times and numbers in the language Studio is shown in. */
export function useFormat(): Formatters {
  const { i18n } = useTranslation();
  const language: Language = i18n.language === "de" ? "de" : "en";
  return useMemo(() => formatters(language), [language]);
}
