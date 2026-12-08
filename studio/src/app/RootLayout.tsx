import { RouterProvider } from "react-aria-components";
import { Outlet, ScrollRestoration, useHref, useNavigate } from "react-router";

import { ApiProvider } from "../api/ApiProvider";
import { ToastRegion } from "../design-system/Toast";

/**
 * Providers shared by every route: the Core API client and query cache, client-side links
 * for React Aria, and the toast region.
 */
export function RootLayout() {
  const navigate = useNavigate();
  return (
    <ApiProvider>
      <RouterProvider
        navigate={(to, options) => {
          void navigate(to, options);
        }}
        useHref={useHref}
      >
        <Outlet />
        <ToastRegion />
        <ScrollRestoration />
      </RouterProvider>
    </ApiProvider>
  );
}
