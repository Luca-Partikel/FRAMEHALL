import { Check, Minus } from "lucide-react";
import { type ReactNode } from "react";
import { CheckboxButton, CheckboxField, type CheckboxFieldProps } from "react-aria-components";

import { cx } from "./cx";

export interface CheckboxProps extends Omit<CheckboxFieldProps, "className" | "children"> {
  children: ReactNode;
  className?: string;
}

/** A checkbox with a visible label. Supports the indeterminate state. */
export function Checkbox({ children, className, ...props }: CheckboxProps) {
  return (
    <CheckboxField {...props} className={className}>
      <CheckboxButton className="group flex cursor-default items-center gap-3 text-body text-fg data-disabled:opacity-50">
        {({ isSelected, isIndeterminate }) => (
          <>
            <span
              aria-hidden="true"
              className={cx(
                "grid size-5 shrink-0 place-items-center rounded-xs bg-surface-raised ring-1 ring-line-strong focus-ring-target ring-inset",
                "transition-colors duration-(--duration-fast) ease-standard group-hover:ring-fg-muted",
                "group-data-invalid:ring-danger",
                "group-data-indeterminate:bg-accent-solid group-data-indeterminate:text-accent-fg group-data-indeterminate:ring-transparent",
                "group-data-selected:bg-accent-solid group-data-selected:text-accent-fg group-data-selected:ring-transparent",
              )}
            >
              {isIndeterminate ? (
                <Minus className="size-3.5" strokeWidth={3} />
              ) : (
                isSelected && <Check className="size-3.5" strokeWidth={3} />
              )}
            </span>
            {children}
          </>
        )}
      </CheckboxButton>
    </CheckboxField>
  );
}
