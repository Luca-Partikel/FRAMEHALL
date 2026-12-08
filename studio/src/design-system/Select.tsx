import { Check, ChevronDown, CircleAlert } from "lucide-react";
import { type ReactNode } from "react";
import {
  Button,
  FieldError,
  Label,
  ListBox,
  ListBoxItem,
  Popover,
  Select as AriaSelect,
  SelectValue,
  Text,
  type ListBoxItemProps,
  type SelectProps as AriaSelectProps,
} from "react-aria-components";

import { cx } from "./cx";
import { useValidationText } from "./field-messages";
import { fieldDescription, fieldError, fieldInput, fieldLabel } from "./field-styles";

export interface SelectProps<T extends object> extends Omit<
  AriaSelectProps<T>,
  "className" | "children"
> {
  label: string;
  description?: ReactNode;
  /** The options, each a `SelectItem` with an `id`. */
  children: ReactNode;
  className?: string;
}

/** One choice from a list too long to show at once (languages, providers). */
export function Select<T extends object>({
  label,
  description,
  children,
  className,
  ...props
}: SelectProps<T>) {
  const validationText = useValidationText();
  return (
    <AriaSelect {...props} className={cx("group flex flex-col gap-1.5", className)}>
      <Label className={fieldLabel}>{label}</Label>
      <Button
        className={cx(
          fieldInput,
          "flex cursor-default items-center justify-between gap-3 text-start",
          "data-focus-visible:ring-2 data-focus-visible:ring-focus data-pressed:bg-fill",
          "group-data-invalid:ring-danger",
        )}
      >
        <SelectValue className="truncate data-placeholder:text-fg-subtle" />
        <ChevronDown aria-hidden="true" className="size-4 shrink-0 text-fg-muted" />
      </Button>
      {description && (
        <Text slot="description" className={fieldDescription}>
          {description}
        </Text>
      )}
      <FieldError className={fieldError}>
        {(validation) => (
          <>
            <CircleAlert aria-hidden="true" className="size-3.5 shrink-0" />
            {validationText(validation)}
          </>
        )}
      </FieldError>
      <Popover
        offset={6}
        className={cx(
          "z-(--z-overlay) max-h-80 w-(--trigger-width) min-w-48 overflow-auto rounded-lg bg-surface-overlay p-1.5 shadow-3 ring-1 ring-line outline-none",
          "data-entering:animate-fade-in data-exiting:animate-fade-out",
        )}
      >
        <ListBox className="flex flex-col outline-none">{children}</ListBox>
      </Popover>
    </AriaSelect>
  );
}

export interface SelectItemProps extends Omit<ListBoxItemProps, "className" | "children"> {
  children: string;
}

export function SelectItem({ children, ...props }: SelectItemProps) {
  return (
    <ListBoxItem
      {...props}
      textValue={children}
      className={cx(
        "group flex h-10 cursor-default items-center gap-3 rounded-md px-3 text-body text-fg outline-none select-none pointer-coarse:min-h-11",
        "transition-colors duration-(--duration-fast) ease-standard",
        "data-disabled:opacity-40 data-focused:bg-fill-hover data-pressed:bg-fill-pressed",
      )}
    >
      <span className="flex-1 truncate">{children}</span>
      <Check
        aria-hidden="true"
        className="size-4 shrink-0 text-accent opacity-0 group-data-selected:opacity-100"
      />
    </ListBoxItem>
  );
}
