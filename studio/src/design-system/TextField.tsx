import { CircleAlert } from "lucide-react";
import { type ReactNode } from "react";
import {
  FieldError,
  Input,
  Label,
  Text,
  TextField as AriaTextField,
  type TextFieldProps as AriaTextFieldProps,
  type ValidationResult,
} from "react-aria-components";

import { cx } from "./cx";
import { useValidationText } from "./field-messages";
import { fieldDescription, fieldError, fieldInput, fieldLabel } from "./field-styles";

export interface TextFieldProps extends Omit<AriaTextFieldProps, "className" | "children"> {
  label: string;
  description?: ReactNode;
  /** Error text shown when the field is invalid (server-side problem details or local validation). */
  errorMessage?: string | ((validation: ValidationResult) => string);
  placeholder?: string;
  /** Text typed exactly as is (usernames, tokens): no capitalisation, correction or spell check. */
  verbatim?: boolean;
  className?: string;
}

/** A labelled single-line text input with optional description and error message. */
export function TextField({
  label,
  description,
  errorMessage,
  placeholder,
  verbatim = false,
  className,
  ...props
}: TextFieldProps) {
  const validationText = useValidationText();
  return (
    <AriaTextField {...props} className={cx("flex flex-col gap-1.5", className)}>
      <Label className={fieldLabel}>{label}</Label>
      <Input
        className={fieldInput}
        placeholder={placeholder}
        {...(verbatim && { autoCapitalize: "none", autoCorrect: "off", spellCheck: false })}
      />
      {description && (
        <Text slot="description" className={fieldDescription}>
          {description}
        </Text>
      )}
      <FieldError className={fieldError}>
        {(validation) => (
          <>
            <CircleAlert aria-hidden="true" className="size-3.5 shrink-0" />
            {typeof errorMessage === "function"
              ? errorMessage(validation)
              : (errorMessage ?? validationText(validation))}
          </>
        )}
      </FieldError>
    </AriaTextField>
  );
}
