import { RouterProvider } from "react-aria-components";
import { Outlet, ScrollRestoration, useHref, useNavigate } from "react-router";

import { ApiProvider } from "../api/ApiProvider";
import { Intro } from "../brand/Intro";
import { Reveal } from "../brand/Reveal";
import { useIntroShowing } from "../brand/start";
import { ToastRegion } from "../design-system/Toast";

/**
 * Providers shared by every route: the Core API client and query cache, client-side links
 * for React Aria, the toast region, the intro after sign-in and the fade into Studio after a
 * profile was opened.
 */
export function RootLayout() {
  const navigate = useNavigate();
  const introShowing = useIntroShowing();
  return (
    <ApiProvider>
      <RouterProvider
        navigate={(to, options) => {
          void navigate(to, options);
        }}
        useHref={useHref}
      >
        {/* While the intro plays, the page behind it can be neither focused nor read. */}
        <div inert={introShowing} className="contents">
          <Outlet />
          <ToastRegion />
        </div>
        <Intro />
        <Reveal />
        <ScrollRestoration />
      </RouterProvider>
    </ApiProvider>
  );
}
