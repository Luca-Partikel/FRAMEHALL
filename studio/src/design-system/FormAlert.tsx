import { type ReactNode } from "react";

import { cx } from "./cx";

export interface FormAlertProps {
  title: string;
  children?: ReactNode;
  /** `warning` when nothing failed on this form but something still needs the user. */
  tone?: "danger" | "warning";
  /** A button that resolves the problem, below the text. */
  action?: ReactNode;
}

/** A problem shown above a form's fields after a failed submit. Announced at once. */
export function FormAlert({ title, children, tone = "danger", action }: FormAlertProps) {
  return (
    <div
      role="alert"
      className={cx(
        "rounded-md px-4 py-3 text-body-sm",
        tone === "danger" ? "bg-danger-subtle" : "bg-warning-subtle",
      )}
    >
      <p className={cx("font-medium", tone === "danger" ? "text-danger" : "text-warning")}>
        {title}
      </p>
      {children && <p className="mt-1 text-fg-muted">{children}</p>}
      {action && <div className="mt-3">{action}</div>}
    </div>
  );
}

/** A neutral notice above a form (for example, why the user was signed out). */
export function FormNotice({ children }: { children: ReactNode }) {
  return (
    <p role="status" className="rounded-md bg-info-subtle px-4 py-3 text-body-sm text-fg">
      {children}
    </p>
  );
}
