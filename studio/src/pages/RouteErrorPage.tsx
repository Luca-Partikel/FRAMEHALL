import { useTranslation } from "react-i18next";
import { isRouteErrorResponse, useRouteError } from "react-router";

import { ErrorState } from "../design-system/StatePanel";

/**
 * Last-resort error screen for errors thrown while rendering a route. Shows no stack traces
 * or internal details; those go to the browser console for developers.
 */
export function RouteErrorPage() {
  const { t } = useTranslation();
  const error = useRouteError();
  console.error("Studio route error", error);
  const status = isRouteErrorResponse(error) ? error.status : undefined;

  return (
    <main className="grid min-h-dvh place-items-center bg-canvas p-6">
      <h1 className="sr-only">{t("routeError.heading")}</h1>
      <ErrorState
        title={t("routeError.title")}
        description={t("routeError.description")}
        code={status === undefined ? undefined : `http_${status}`}
        onRetry={() => {
          window.location.reload();
        }}
        retryLabel={t("routeError.reload")}
        announce
        className="w-full max-w-lg"
      />
    </main>
  );
}
