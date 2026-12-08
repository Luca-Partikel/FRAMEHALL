import { type RouteObject } from "react-router";

import { HomePage } from "../pages/HomePage";
import { NotFoundPage } from "../pages/NotFoundPage";
import { RouteErrorPage } from "../pages/RouteErrorPage";
import { AppShell } from "../shell/AppShell";
import { RootLayout } from "./RootLayout";
import { StartupScreen } from "./StartupScreen";

export const routes: RouteObject[] = [
  {
    element: <RootLayout />,
    errorElement: <RouteErrorPage />,
    hydrateFallbackElement: <StartupScreen />,
    children: [
      {
        element: <AppShell />,
        children: [
          { index: true, element: <HomePage /> },
          {
            path: "design-system",
            // The gallery is large and rarely opened: load it on demand.
            lazy: async () => {
              const { DesignSystemPage } = await import("../pages/design-system/DesignSystemPage");
              return { Component: DesignSystemPage };
            },
          },
          { path: "*", element: <NotFoundPage /> },
        ],
      },
    ],
  },
];
