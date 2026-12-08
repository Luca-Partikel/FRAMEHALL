import { Check } from "lucide-react";
import { type ReactNode } from "react";
import {
  Header,
  Menu as AriaMenu,
  MenuItem as AriaMenuItem,
  MenuSection as AriaMenuSection,
  Popover,
  Separator,
  type MenuItemProps as AriaMenuItemProps,
  type MenuSectionProps as AriaMenuSectionProps,
  type MenuProps as AriaMenuProps,
  type PopoverProps,
} from "react-aria-components";

import { cx } from "./cx";

export { MenuTrigger } from "react-aria-components";

export interface MenuProps<T> extends Omit<AriaMenuProps<T>, "className"> {
  placement?: PopoverProps["placement"];
  className?: string;
}

/** A list of actions in a popover. Use inside `MenuTrigger` after the trigger button. */
export function Menu<T extends object>({
  placement = "top start",
  className,
  ...props
}: MenuProps<T>) {
  return (
    <Popover
      placement={placement}
      offset={8}
      className={cx(
        "z-(--z-overlay) min-w-56 overflow-hidden rounded-lg bg-surface-overlay p-1.5 shadow-3 ring-1 ring-line outline-none",
        "data-entering:animate-fade-in data-exiting:animate-fade-out",
      )}
    >
      <AriaMenu {...props} className={cx("flex flex-col outline-none", className)} />
    </Popover>
  );
}

export interface MenuItemProps extends Omit<AriaMenuItemProps, "className" | "children"> {
  icon?: ReactNode;
  /** `danger` for actions that end something (signing out, deleting). */
  tone?: "default" | "danger";
  children: ReactNode;
}

export function MenuItem({ icon, tone = "default", children, ...props }: MenuItemProps) {
  return (
    <AriaMenuItem
      {...props}
      textValue={props.textValue ?? (typeof children === "string" ? children : undefined)}
      className={cx(
        "flex h-10 cursor-default items-center gap-3 rounded-md px-3 text-body outline-none select-none pointer-coarse:min-h-11",
        "transition-colors duration-(--duration-fast) ease-standard [&_svg]:size-4 [&_svg]:shrink-0",
        "data-disabled:opacity-40 data-focused:bg-fill-hover data-pressed:bg-fill-pressed",
        "data-focus-visible:ring-2 data-focus-visible:ring-focus data-focus-visible:ring-inset",
        tone === "danger" ? "text-danger" : "text-fg",
      )}
    >
      {({ isSelected, selectionMode }) => (
        <>
          {icon}
          <span className="min-w-0 flex-1 truncate">{children}</span>
          {selectionMode !== "none" && (
            <Check aria-hidden="true" className={cx("text-accent", !isSelected && "invisible")} />
          )}
        </>
      )}
    </AriaMenuItem>
  );
}

export interface MenuSectionProps<T> extends Omit<
  AriaMenuSectionProps<T>,
  "className" | "children"
> {
  /** Shown above the section's items, in sentence case. */
  title: string;
  children: ReactNode;
}

/**
 * A group of menu items under a title. With `selectionMode`, its items are settings that turn
 * on and off, each with a check mark when on.
 */
export function MenuSection<T extends object>({ title, children, ...props }: MenuSectionProps<T>) {
  return (
    <AriaMenuSection {...props} className="flex flex-col">
      <Header className="px-3 pt-1.5 pb-1 text-caption font-medium text-fg-subtle">{title}</Header>
      {children}
    </AriaMenuSection>
  );
}

export function MenuSeparator() {
  return <Separator className="mx-1.5 my-1.5 h-px bg-line" />;
}
