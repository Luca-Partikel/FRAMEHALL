import { render } from "@testing-library/react";
import { type ReactElement } from "react";
import { RouterProvider, createMemoryRouter, type RouteObject } from "react-router";

/** Renders the given routes in a memory router at `path`. */
export function renderRoutes(routes: RouteObject[], path = "/") {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  return { router, ...render(<RouterProvider router={router} />) };
}

/** Renders a single element inside a memory router (for components that use links). */
export function renderWithRouter(element: ReactElement, path = "/") {
  return renderRoutes([{ path: "*", element }], path);
}
