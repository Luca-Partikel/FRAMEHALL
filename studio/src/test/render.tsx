import { type QueryClient } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { type ReactElement } from "react";
import { RouterProvider, createMemoryRouter, type RouteObject } from "react-router";

import { ApiProvider } from "../api/ApiProvider";
import { LocaleProvider } from "../i18n/LocaleProvider";

/** Renders the given routes in a memory router at `path`, as the app does. */
export function renderRoutes(routes: RouteObject[], path = "/") {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  return {
    router,
    ...render(
      <LocaleProvider>
        <RouterProvider router={router} />
      </LocaleProvider>,
    ),
  };
}

/** Renders a single element inside a memory router (for components that use links). */
export function renderWithRouter(element: ReactElement, path = "/") {
  return renderRoutes([{ path: "*", element }], path);
}

/** Renders an element with a fresh API client and query cache (fetch is mocked per test). */
export function renderWithApi(element: ReactElement, options: { queryClient?: QueryClient } = {}) {
  return render(<ApiProvider queryClient={options.queryClient}>{element}</ApiProvider>);
}
