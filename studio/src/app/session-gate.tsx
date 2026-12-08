import { Navigate, Outlet, useLocation } from "react-router";

import { useMe, useSetupStatus } from "../api/auth";
import { describeError } from "../api/problem";
import { useStickyError } from "../api/use-sticky-error";
import { ErrorState } from "../design-system/StatePanel";
import { Wordmark } from "../design-system/Wordmark";
import { withNext } from "./next-path";
import { StartupScreen } from "./StartupScreen";

/**
 * Lets signed-in sessions through. Sends everyone else to first-run setup or sign-in,
 * and accounts with a temporary password to the password change.
 */
export function RequireSession() {
  const location = useLocation();
  const here = location.pathname + location.search;
  const setup = useSetupStatus();
  const me = useMe();
  const failure = useStickyError(me);
  const setupFailure = useStickyError(setup);

  if (setup.data?.setup_required) return <Navigate to="/setup" replace />;
  if (me.data === null) return <Navigate to={withNext("/sign-in", here)} replace />;
  if (me.data === undefined) {
    const error = failure ?? setupFailure;
    if (!error) return <StartupScreen />;
    const message = describeError(error);
    return (
      <div className="grid min-h-dvh place-items-center bg-canvas px-4">
        <main id="main" className="flex w-full max-w-lg flex-col items-center gap-8">
          <span className="sr-only">FRAMEHALL Studio</span>
          <Wordmark />
          <ErrorState
            title={message.title}
            description={message.description}
            code={message.code}
            retrying={me.isFetching || setup.isFetching}
            onRetry={() => {
              void me.refetch();
              void setup.refetch();
            }}
            className="w-full"
          />
        </main>
      </div>
    );
  }
  if (me.data.user.password_change_required && location.pathname !== "/change-password") {
    return <Navigate to={withNext("/change-password", here)} replace />;
  }
  return <Outlet />;
}

/** Lets sessions with an active profile through; others choose one first. */
export function RequireProfile() {
  const location = useLocation();
  const me = useMe();
  if (!me.data?.session.profile_id) {
    return <Navigate to={withNext("/profiles", location.pathname + location.search)} replace />;
  }
  return <Outlet />;
}
