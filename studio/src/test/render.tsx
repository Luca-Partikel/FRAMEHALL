import { type QueryClient } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { type ReactElement } from "react";
import { RouterProvider, createMemoryRouter, type RouteObject } from "react-router";

import { ApiProvider } from "../api/ApiProvider";

/** Renders the given routes in a memory router at `path`. */
export function renderRoutes(routes: RouteObject[], path = "/") {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  return { router, ...render(<RouterProvider router={router} />) };
}

/** Renders a single element inside a memory router (for components that use links). */
export function renderWithRouter(element: ReactElement, path = "/") {
  return renderRoutes([{ path: "*", element }], path);
}

/** Renders an element with a fresh API client and query cache (fetch is mocked per test). */
export function renderWithApi(element: ReactElement, options: { queryClient?: QueryClient } = {}) {
  return render(<ApiProvider queryClient={options.queryClient}>{element}</ApiProvider>);
}
