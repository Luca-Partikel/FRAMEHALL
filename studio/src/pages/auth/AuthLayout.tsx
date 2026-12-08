import { type ReactNode } from "react";

import { useSystemInfo } from "../../api/system";
import { HallBackdrop } from "../../brand/HallBackdrop";
import { cx } from "../../design-system/cx";
import { Wordmark } from "../../design-system/Wordmark";

export interface AuthLayoutProps {
  title: string;
  description?: ReactNode;
  /**
   * Where the person is, shown at the top right next to the wordmark: "Signed in as anna",
   * "Step 1 of 2". Plain text, not a label above the title.
   */
  context?: ReactNode;
  /**
   * `form`: one narrow column on the hall backdrop, on its dark left side on wide screens.
   * `wide`: one column for content that needs the width (the profile choice), without backdrop.
   */
  width?: "form" | "wide";
  children: ReactNode;
}

/**
 * Full-screen layout for everything before the app shell: setup, sign-in, password
 * change and profile selection. The footer names the server Studio is talking to.
 */
export function AuthLayout({
  title,
  description,
  context,
  width = "form",
  children,
}: AuthLayoutProps) {
  const info = useSystemInfo();
  return (
    <div className="relative isolate flex min-h-dvh flex-col bg-canvas text-fg">
      {width === "form" && <HallBackdrop />}
      <header className="flex items-center justify-between gap-4 px-6 pt-6 sm:px-10 sm:pt-8">
        <span className="sr-only">FRAMEHALL Studio</span>
        <Wordmark />
        {context && <p className="text-right text-body-sm text-fg-muted">{context}</p>}
      </header>
      <main
        id="main"
        className={cx(
          "flex flex-1 px-6 sm:px-10",
          // Narrow screens: the content starts below the doorway in the backdrop band.
          width === "form"
            ? "items-start pt-52 pb-12 sm:pt-64 lg:items-center lg:py-16"
            : "items-center py-12 lg:py-16",
        )}
      >
        <div className={cx("mx-auto w-full", width === "form" ? "max-w-6xl" : "max-w-4xl")}>
          <div className={cx(width === "form" && "max-w-md")}>
            <h1 className="font-display text-display-3 text-balance text-fg sm:text-display-2">
              {title}
            </h1>
            {description && (
              <div className="mt-4 max-w-md text-body-lg text-pretty text-fg-muted">
                {description}
              </div>
            )}
            <div className="mt-10">{children}</div>
          </div>
        </div>
      </main>
      <footer className="border-t border-line px-6 py-4 text-caption text-fg-subtle sm:px-10">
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
