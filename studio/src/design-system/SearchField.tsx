import { Search, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  Button,
  Input,
  Label,
  SearchField as AriaSearchField,
  type SearchFieldProps as AriaSearchFieldProps,
} from "react-aria-components";

import { cx } from "./cx";
import { fieldInput, fieldLabel } from "./field-styles";

export interface SearchFieldProps extends Omit<AriaSearchFieldProps, "className" | "children"> {
  /** Accessible label. Shown only when `showLabel` is true. */
  label: string;
  showLabel?: boolean;
  placeholder?: string;
  className?: string;
}

/** Search input with a clear button. Escape clears the value. */
export function SearchField({
  label,
  showLabel = false,
  placeholder,
  className,
  ...props
}: SearchFieldProps) {
  const { t } = useTranslation();
  return (
    <AriaSearchField {...props} className={cx("group flex flex-col gap-1.5", className)}>
      <Label className={showLabel ? fieldLabel : "sr-only"}>{label}</Label>
      <div className="relative">
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute top-1/2 left-3.5 size-4 -translate-y-1/2 text-fg-subtle"
        />
        <Input
          placeholder={placeholder}
          className={cx(fieldInput, "pr-10 pl-10 [&::-webkit-search-cancel-button]:hidden")}
        />
        <Button
          aria-label={t("fields.clearSearch")}
          className="absolute top-1/2 right-2 grid size-7 -translate-y-1/2 place-items-center rounded-sm text-fg-muted focus-ring group-data-empty:hidden hover:bg-fill-hover hover:text-fg"
        >
          <X aria-hidden="true" className="size-4" />
        </Button>
      </div>
    </AriaSearchField>
  );
}
