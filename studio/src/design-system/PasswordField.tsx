import { CircleAlert, Eye, EyeOff } from "lucide-react";
import { type ReactNode, useState } from "react";
import {
  FieldError,
  Group,
  Input,
  Label,
  Text,
  TextField as AriaTextField,
  ToggleButton,
  type TextFieldProps as AriaTextFieldProps,
} from "react-aria-components";
import { useTranslation } from "react-i18next";

import { cx } from "./cx";
import { useValidationText } from "./field-messages";
import { fieldDescription, fieldError, fieldInput, fieldLabel } from "./field-styles";

export interface PasswordFieldProps extends Omit<
  AriaTextFieldProps,
  "className" | "children" | "type"
> {
  label: string;
  description?: ReactNode;
  /** Error text shown when the field is invalid; defaults to the validation messages. */
  errorMessage?: string;
  /** `current-password` for sign-in, `new-password` where a password is chosen. */
  autoComplete?: "current-password" | "new-password";
  className?: string;
}

/**
 * A password input with a button that shows or hides what was typed. Password managers
 * recognise it through `autoComplete`.
 */
export function PasswordField({
  label,
  description,
  errorMessage,
  autoComplete = "current-password",
  className,
  ...props
}: PasswordFieldProps) {
  const { t } = useTranslation();
  const validationText = useValidationText();
  const [visible, setVisible] = useState(false);
  return (
    <AriaTextField
      {...props}
      type={visible ? "text" : "password"}
      autoComplete={autoComplete}
      className={cx("flex flex-col gap-1.5", className)}
    >
      <Label className={fieldLabel}>{label}</Label>
      <Group className="relative">
        <Input
          className={cx(fieldInput, "pr-12")}
          spellCheck={false}
          autoCapitalize="none"
          autoCorrect="off"
        />
        <ToggleButton
          aria-label={t("fields.showPassword")}
          isSelected={visible}
          onChange={setVisible}
          className={cx(
            "absolute inset-y-0 right-1 my-auto grid size-9 cursor-default place-items-center rounded-sm text-fg-muted focus-ring",
            "transition-colors duration-(--duration-fast) ease-standard hover:bg-fill hover:text-fg",
          )}
        >
          {visible ? (
            <EyeOff aria-hidden="true" className="size-4" />
          ) : (
            <Eye aria-hidden="true" className="size-4" />
          )}
        </ToggleButton>
      </Group>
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
    </AriaTextField>
  );
}
