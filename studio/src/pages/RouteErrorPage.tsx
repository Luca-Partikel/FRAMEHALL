import { isRouteErrorResponse, useRouteError } from "react-router";

import { ErrorState } from "../design-system/StatePanel";

/**
 * Last-resort error screen for errors thrown while rendering a route. Shows no stack traces
 * or internal details; those go to the browser console for developers.
 */
export function RouteErrorPage() {
  const error = useRouteError();
  console.error("Studio route error", error);
  const status = isRouteErrorResponse(error) ? error.status : undefined;

  return (
    <main className="grid min-h-dvh place-items-center bg-canvas p-6">
      <h1 className="sr-only">Studio error</h1>
      <ErrorState
        title="Studio could not show this page"
        description="An unexpected error occurred. Reloading usually helps; if it keeps happening, check the server logs."
        code={status === undefined ? undefined : `http_${status}`}
        onRetry={() => {
          window.location.reload();
        }}
        retryLabel="Reload Studio"
        announce
        className="w-full max-w-lg"
      />
    </main>
  );
}
