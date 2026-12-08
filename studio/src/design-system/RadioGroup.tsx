import { CircleAlert } from "lucide-react";
import { type ReactNode } from "react";
import {
  FieldError,
  Label,
  RadioButton,
  RadioField,
  RadioGroup as AriaRadioGroup,
  Text,
  type RadioFieldProps,
  type RadioGroupProps as AriaRadioGroupProps,
} from "react-aria-components";

import { cx } from "./cx";
import { useValidationText } from "./field-messages";
import { fieldDescription, fieldError, fieldLabel } from "./field-styles";

export interface RadioGroupProps extends Omit<AriaRadioGroupProps, "className" | "children"> {
  label: string;
  description?: ReactNode;
  /** The options, each a `Radio` with a `value`. */
  children: ReactNode;
  className?: string;
}

/** One choice from a few options, all visible at once (roles, age limits). */
export function RadioGroup({ label, description, children, className, ...props }: RadioGroupProps) {
  const validationText = useValidationText();
  return (
    <AriaRadioGroup {...props} className={cx("flex flex-col gap-1.5", className)}>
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
    </AriaRadioGroup>
  );
}

export interface RadioProps extends Omit<RadioFieldProps, "className" | "children"> {
  children: ReactNode;
  /** A second line under the option's name. */
  description?: ReactNode;
}

/** One option of a `RadioGroup`. */
export function Radio({ children, description, ...props }: RadioProps) {
  return (
    <RadioField {...props}>
      <RadioButton className="group flex cursor-default items-start gap-3 text-body text-fg data-disabled:opacity-50">
        <span
          aria-hidden="true"
          className={cx(
            "mt-0.5 grid size-5 shrink-0 place-items-center rounded-full bg-surface-raised ring-1 ring-line-strong focus-ring-target ring-inset",
            "transition-colors duration-(--duration-fast) ease-standard group-hover:ring-fg-muted",
            "group-data-selected:bg-accent-solid group-data-selected:ring-transparent",
          )}
        >
          <span className="size-2 scale-0 rounded-full bg-accent-fg transition-transform duration-(--duration-fast) ease-standard group-data-selected:scale-100" />
        </span>
        <span className="flex flex-col">
          {children}
          {description && <span className="text-caption text-fg-muted">{description}</span>}
        </span>
      </RadioButton>
    </RadioField>
  );
}
