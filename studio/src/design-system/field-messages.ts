import { useTranslation } from "react-i18next";
import { type ValidationResult } from "react-aria-components";

/**
 * The text of a field's validation result. An empty required field gets Studio's own
 * sentence, since the browser would phrase it in the device's language, not Studio's.
 */
export function useValidationText(): (validation: ValidationResult) => string {
  const { t } = useTranslation();
  return (validation) =>
    validation.validationDetails.valueMissing && !validation.validationDetails.customError
      ? t("fields.required")
      : validation.validationErrors.join(" ");
}
