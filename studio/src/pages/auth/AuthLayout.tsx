import { type ReactNode } from "react";

import { useSystemInfo } from "../../api/system";
import { cx } from "../../design-system/cx";
import { Wordmark } from "../../design-system/Wordmark";

export interface AuthLayoutProps {
  /** Small label above the title, such as "First-run setup". */
  eyebrow?: string;
  title: string;
  description?: ReactNode;
  /** `wide` for the profile picker; forms use the default. */
  width?: "form" | "wide";
  /** Put the content on a raised card (forms). */
  card?: boolean;
  children: ReactNode;
}

/**
 * Full-screen layout for everything before the app shell: setup, sign-in, password
 * change and profile selection. The footer names the server Studio is talking to.
 */
export function AuthLayout({
  eyebrow,
  title,
  description,
  width = "form",
  card = true,
  children,
}: AuthLayoutProps) {
  const info = useSystemInfo();
  return (
    <div className="flex min-h-dvh flex-col bg-canvas text-fg">
      <header className="px-6 pt-6 sm:px-10 sm:pt-8">
        <span className="sr-only">FRAMEHALL Studio</span>
        <Wordmark />
      </header>
      <main
        id="main"
        className="flex flex-1 flex-col items-center justify-center px-4 py-12 sm:px-6"
      >
        <div className={cx("w-full", width === "form" ? "max-w-md" : "max-w-4xl")}>
          <div className={cx(width === "wide" && "text-center")}>
            {eyebrow && <p className="eyebrow text-accent">{eyebrow}</p>}
            <h1 className="mt-3 font-display text-display-2 text-fg">{title}</h1>
            {description && <div className="mt-3 text-body-lg text-fg-muted">{description}</div>}
          </div>
          <div
            className={cx(
              "mt-8",
              card && "rounded-xl bg-surface p-6 shadow-2 ring-1 ring-line ring-inset sm:p-8",
            )}
          >
            {children}
          </div>
        </div>
      </main>
      <footer className="px-6 pb-6 text-center text-caption text-fg-subtle sm:px-10">
        {info.data ? (
          <>
            {info.data.server_name} · {info.data.product} Core {info.data.version}
          </>
        ) : (
          "FRAMEHALL Studio"
        )}
      </footer>
    </div>
  );
}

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
