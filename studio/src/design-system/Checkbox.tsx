import { Check, CircleAlert, Minus } from "lucide-react";
import { type ReactNode } from "react";
import {
  CheckboxButton,
  CheckboxField,
  CheckboxGroup as AriaCheckboxGroup,
  FieldError,
  Label,
  Text,
  type CheckboxFieldProps,
  type CheckboxGroupProps as AriaCheckboxGroupProps,
} from "react-aria-components";

import { cx } from "./cx";
import { useValidationText } from "./field-messages";
import { fieldDescription, fieldError, fieldLabel } from "./field-styles";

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

export interface CheckboxGroupProps extends Omit<AriaCheckboxGroupProps, "className" | "children"> {
  label: string;
  description?: ReactNode;
  /** The checkboxes, each with a `value`. */
  children: ReactNode;
  className?: string;
}

/** Several checkboxes under one label, for choosing any number of options. */
export function CheckboxGroup({
  label,
  description,
  children,
  className,
  ...props
}: CheckboxGroupProps) {
  const validationText = useValidationText();
  return (
    <AriaCheckboxGroup {...props} className={cx("flex flex-col gap-1.5", className)}>
      <Label className={fieldLabel}>{label}</Label>
      {description && (
        <Text slot="description" className={fieldDescription}>
          {description}
        </Text>
      )}
      <div className="mt-1.5 flex flex-col gap-3">{children}</div>
      <FieldError className={fieldError}>
        {(validation) => (
          <>
            <CircleAlert aria-hidden="true" className="size-3.5 shrink-0" />
            {validationText(validation)}
          </>
        )}
      </FieldError>
    </AriaCheckboxGroup>
  );
}
