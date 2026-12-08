import { type ReactNode } from "react";

import { useSystemInfo } from "../../api/system";
import { HallBackdrop } from "../../brand/HallBackdrop";
import { Wordmark } from "../../design-system/Wordmark";
import { LanguageSwitch } from "../../i18n/LanguageMenu";

export interface AuthLayoutProps {
  title: string;
  description?: ReactNode;
  /**
   * Where the person is, shown at the top right next to the wordmark: "Signed in as anna",
   * "Step 1 of 2". Plain text, not a label above the title.
   */
  context?: ReactNode;
  children: ReactNode;
}

/**
 * Full-screen layout for setup, sign-in and the password change: one narrow column on the
 * hall backdrop, on its dark left side on wide screens. The footer names the server Studio
 * is talking to and offers the language. (The profile choice is a scene of its own:
 * hall/ProfileHall.tsx.)
 */
export function AuthLayout({ title, description, context, children }: AuthLayoutProps) {
  const info = useSystemInfo();
  return (
    <div className="relative isolate flex min-h-dvh flex-col bg-canvas text-fg">
      <HallBackdrop />
      <header className="flex items-center justify-between gap-4 px-6 pt-6 sm:px-10 sm:pt-8">
        <span className="sr-only">FRAMEHALL Studio</span>
        <Wordmark />
        {context && <p className="text-right text-body-sm text-fg-muted">{context}</p>}
      </header>
      <main
        id="main"
        // Narrow screens: the content starts below the doorway in the backdrop band.
        className="flex flex-1 items-start px-6 pt-52 pb-12 sm:px-10 sm:pt-64 lg:items-center lg:py-16"
      >
        <div className="mx-auto w-full max-w-6xl">
          <div className="max-w-md">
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
      <footer className="flex items-center justify-between gap-4 border-t border-line px-6 py-2 text-caption text-fg-subtle sm:px-10">
        <p className="min-w-0 truncate">
          {info.data ? (
            <>
              {info.data.server_name} · {info.data.product} Core {info.data.version}
            </>
          ) : (
            "FRAMEHALL Studio"
          )}
        </p>
        <LanguageSwitch className="-mr-3 shrink-0" />
      </footer>
    </div>
  );
}
