import { type ReactNode } from "react";
import { I18nProvider } from "react-aria-components";

import { useFormat } from "./format";

/** Gives React Aria the locale of Studio's language, for its own strings and formats. */
export function LocaleProvider({ children }: { children: ReactNode }) {
  const { locale } = useFormat();
  return <I18nProvider locale={locale}>{children}</I18nProvider>;
}
