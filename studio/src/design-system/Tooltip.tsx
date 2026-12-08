import { type ReactNode } from "react";
import {
  Tooltip as AriaTooltip,
  TooltipTrigger,
  type TooltipProps as AriaTooltipProps,
} from "react-aria-components";

export { TooltipTrigger };

export interface TooltipProps extends Omit<AriaTooltipProps, "className" | "children"> {
  children: ReactNode;
}

/**
 * A short visual hint for a focusable element. Supplementary only: the element must already
 * have an accessible name.
 */
export function Tooltip({ children, offset = 8, ...props }: TooltipProps) {
  return (
    <AriaTooltip
      {...props}
      offset={offset}
      className="rounded-sm bg-surface-inverse px-2.5 py-1.5 text-body-sm font-medium text-fg-inverse shadow-2 data-entering:animate-fade-in data-exiting:animate-fade-out"
    >
      {children}
    </AriaTooltip>
  );
}
