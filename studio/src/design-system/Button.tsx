import { type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  Button as AriaButton,
  Link as AriaLink,
  type ButtonProps as AriaButtonProps,
  type LinkProps as AriaLinkProps,
} from "react-aria-components";

import { buttonStyles, type ButtonSize, type ButtonVariant } from "./button-styles";
import { cx } from "./cx";
import { Spinner } from "./Spinner";

interface CommonProps {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** Icon rendered before the label. */
  icon?: ReactNode;
  className?: string;
  children?: ReactNode;
}

export interface ButtonProps extends Omit<AriaButtonProps, "className" | "children">, CommonProps {
  /** Label announced while `isPending` is true; "Working" when left out. */
  pendingLabel?: string;
}

/**
 * The FRAMEHALL button. `primary` is for the one main action of a view, `secondary` for
 * everything else, `ghost` for toolbars and dense lists, `danger` for destructive actions.
 */
export function Button({
  variant,
  size,
  icon,
  className,
  children,
  pendingLabel,
  ...props
}: ButtonProps) {
  const { t } = useTranslation();
  return (
    <AriaButton {...props} className={buttonStyles({ variant, size, className })}>
      {({ isPending }) => (
        <>
          <span className={cx("inline-flex items-center gap-2", isPending && "invisible")}>
            {icon}
            {children}
          </span>
          {isPending && (
            <span className="absolute inset-0 grid place-items-center">
              <Spinner label={pendingLabel ?? t("common.working")} />
            </span>
          )}
        </>
      )}
    </AriaButton>
  );
}

export interface IconButtonProps extends Omit<
  AriaButtonProps,
  "className" | "children" | "aria-label"
> {
  /** Required: icon-only buttons need an accessible name. */
  "aria-label": string;
  icon: ReactNode;
  variant?: ButtonVariant;
  size?: ButtonSize;
  className?: string;
}

/** A square button that shows only an icon. The label is required and announced. */
export function IconButton({
  icon,
  variant = "ghost",
  size = "md",
  className,
  ...props
}: IconButtonProps) {
  return (
    <AriaButton {...props} className={buttonStyles({ variant, size, iconOnly: true, className })}>
      {icon}
    </AriaButton>
  );
}

export interface LinkButtonProps
  extends Omit<AriaLinkProps, "className" | "children">, CommonProps {}

/** A link that looks like a button: for navigation, never for actions. */
export function LinkButton({
  variant,
  size,
  icon,
  className,
  children,
  ...props
}: LinkButtonProps) {
  return (
    <AriaLink {...props} className={buttonStyles({ variant, size, className })}>
      {icon}
      {children}
    </AriaLink>
  );
}
