import { type ReactNode } from "react";
import { SwitchButton, SwitchField, type SwitchFieldProps } from "react-aria-components";

import { cx } from "./cx";

export interface SwitchProps extends Omit<SwitchFieldProps, "className" | "children"> {
  children: ReactNode;
  className?: string;
}

/** An on/off setting that applies immediately. Use a checkbox inside forms that are submitted. */
export function Switch({ children, className, ...props }: SwitchProps) {
  return (
    <SwitchField {...props} className={className}>
      <SwitchButton className="group flex cursor-default items-center gap-3 text-body text-fg data-disabled:opacity-50">
        <span
          aria-hidden="true"
          className={cx(
            "flex h-6 w-10 shrink-0 items-center rounded-full bg-fill-pressed p-0.5 ring-1 ring-line focus-ring-target ring-inset",
            "transition-colors duration-(--duration-fast) ease-standard",
            "group-hover:bg-fill-hover group-data-selected:bg-accent-solid group-data-selected:ring-transparent",
          )}
        >
          <span className="size-5 rounded-full bg-fg shadow-1 transition-transform duration-(--duration-base) ease-standard group-data-selected:translate-x-4 group-data-selected:bg-accent-fg" />
        </span>
        {children}
      </SwitchButton>
    </SwitchField>
  );
}
