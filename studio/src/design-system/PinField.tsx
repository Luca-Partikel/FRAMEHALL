import { CircleAlert } from "lucide-react";
import { type ReactNode, type SyntheticEvent, useState } from "react";
import {
  FieldError,
  Input,
  Label,
  Text,
  TextField as AriaTextField,
  type TextFieldProps as AriaTextFieldProps,
} from "react-aria-components";
import { useTranslation } from "react-i18next";

import { cx } from "./cx";
import { useValidationText } from "./field-messages";
import { fieldDescription, fieldError, fieldLabel } from "./field-styles";
import { Spinner } from "./Spinner";

/** Profile PINs are exactly this many digits (Core: `^[0-9]{4}$`). */
export const PIN_LENGTH = 4;

const SLOTS = Array.from({ length: PIN_LENGTH }, (_, index) => index);

export interface PinFieldProps extends Omit<
  AriaTextFieldProps,
  | "className"
  | "children"
  | "type"
  | "inputMode"
  | "maxLength"
  | "minLength"
  | "pattern"
  | "autoComplete"
  | "onChange"
> {
  label: string;
  description?: ReactNode;
  /** Error text shown when the field is invalid; defaults to the validation messages. */
  errorMessage?: string;
  /** Called with the digits typed so far; anything that is not a digit is dropped. */
  onChange?: (value: string) => void;
  /** Called once the last digit is in, with the whole PIN: the check starts without a button. */
  onComplete?: (pin: string) => void;
  /** Shows a spinner beside the slots and announces `pendingLabel` ("Checking the PIN") while the PIN is checked. */
  isPending?: boolean;
  pendingLabel?: string;
  className?: string;
}

/** Keeps the caret after the last digit, so a slot is never edited out of order. */
function keepCaretAtEnd(event: SyntheticEvent<HTMLInputElement>) {
  const input = event.currentTarget;
  const end = input.value.length;
  if (input.selectionStart !== end || input.selectionEnd !== end) {
    input.setSelectionRange(end, end);
  }
}

/**
 * A 4-digit PIN entry: four slots over one masked, numeric input, so assistive technology
 * and password managers see a single field. Typing the fourth digit calls `onComplete`;
 * there is no slot after it and no button to press.
 */
export function PinField({
  label,
  description,
  errorMessage,
  value,
  defaultValue,
  onChange,
  onComplete,
  isPending = false,
  pendingLabel,
  onFocusChange,
  className,
  ...props
}: PinFieldProps) {
  const { t } = useTranslation();
  const validationText = useValidationText();
  const [ownValue, setOwnValue] = useState(defaultValue ?? "");
  const [focused, setFocused] = useState(false);
  const pin = value ?? ownValue;

  const change = (typed: string) => {
    const next = typed.replace(/\D/g, "").slice(0, PIN_LENGTH);
    if (value === undefined) setOwnValue(next);
    onChange?.(next);
    if (next.length === PIN_LENGTH && next !== pin) onComplete?.(next);
  };

  return (
    <AriaTextField
      {...props}
      value={pin}
      onChange={change}
      onFocusChange={(isFocused) => {
        setFocused(isFocused);
        onFocusChange?.(isFocused);
      }}
      type="password"
      inputMode="numeric"
      autoComplete="off"
      className={cx("flex flex-col gap-1.5", className)}
    >
      {({ isInvalid, isDisabled, isReadOnly }) => (
        <>
          <Label className={fieldLabel}>{label}</Label>
          <div className="flex items-center gap-3">
            <div
              className={cx(
                "relative grid w-full max-w-62 grid-cols-4 gap-2",
                // Read-only with a partial PIN means waiting (a rate limit): shown dimmed.
                (isDisabled || (isReadOnly && pin.length < PIN_LENGTH)) && "opacity-50",
              )}
            >
              {SLOTS.map((slot) => {
                const filled = slot < pin.length;
                const active = focused && slot === Math.min(pin.length, PIN_LENGTH - 1);
                return (
                  <div
                    key={slot}
                    aria-hidden="true"
                    data-slot={filled ? "filled" : "empty"}
                    className={cx(
                      "grid h-12 min-w-0 place-items-center rounded-md bg-surface-raised ring-inset sm:h-14",
                      "transition-[box-shadow] duration-(--duration-fast) ease-standard",
                      active
                        ? "ring-2 ring-focus"
                        : cx("ring-1", isInvalid ? "ring-danger" : "ring-line"),
                    )}
                  >
                    {filled && <span className="size-2.5 rounded-full bg-fg" />}
                  </div>
                );
              })}
              <Input
                className={cx(
                  "absolute inset-0 size-full cursor-text appearance-none rounded-md bg-transparent",
                  "text-[16px] text-transparent caret-transparent outline-none selection:bg-transparent",
                  "disabled:cursor-not-allowed [&::-ms-reveal]:hidden",
                )}
                spellCheck={false}
                autoCorrect="off"
                autoCapitalize="none"
                // Password managers: this is a profile PIN, not an account password.
                data-1p-ignore=""
                data-lpignore="true"
                onSelect={keepCaretAtEnd}
              />
            </div>
            <span
              aria-hidden="true"
              className="grid size-5 shrink-0 place-items-center text-fg-muted"
            >
              {isPending && <Spinner />}
            </span>
          </div>
          <span role="status" className="sr-only">
            {isPending ? (pendingLabel ?? t("fields.checkingPin")) : ""}
          </span>
          {description && (
            <Text slot="description" className={fieldDescription}>
              {description}
            </Text>
          )}
          <FieldError className={fieldError}>
            {(validation) => (
              <>
                <CircleAlert aria-hidden="true" className="size-3.5 shrink-0" />
                {errorMessage ?? validationText(validation)}
              </>
            )}
          </FieldError>
        </>
      )}
    </AriaTextField>
  );
}
