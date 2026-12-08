import { type RouteObject } from "react-router";

import { DevicesPage } from "../pages/accounts/DevicesPage";
import { ProfilesPage } from "../pages/accounts/ProfilesPage";
import { UserPage } from "../pages/accounts/UserPage";
import { UsersPage } from "../pages/accounts/UsersPage";
import { ChangePasswordPage } from "../pages/auth/ChangePasswordPage";
import { ProfilePickerPage } from "../pages/auth/ProfilePickerPage";
import { SetupPage } from "../pages/auth/SetupPage";
import { SignInPage } from "../pages/auth/SignInPage";
import { HomePage } from "../pages/HomePage";
import { NotFoundPage } from "../pages/NotFoundPage";
import { RouteErrorPage } from "../pages/RouteErrorPage";
import { SettingsPage } from "../pages/settings/SettingsPage";
import { AppShell } from "../shell/AppShell";
import { RootLayout } from "./RootLayout";
import { RequirePermission, RequireProfile, RequireSession } from "./session-gate";
import { StartupScreen } from "./StartupScreen";

export const routes: RouteObject[] = [
  {
    element: <RootLayout />,
    errorElement: <RouteErrorPage />,
    hydrateFallbackElement: <StartupScreen />,
    children: [
      // Before a session exists.
      { path: "setup", element: <SetupPage /> },
      { path: "sign-in", element: <SignInPage /> },
      {
        element: <RequireSession />,
        children: [
          { path: "change-password", element: <ChangePasswordPage /> },
          { path: "profiles", element: <ProfilePickerPage /> },
          {
            element: <RequireProfile />,
            children: [
              {
                element: <AppShell />,
                children: [
                  { index: true, element: <HomePage /> },
                  {
                    path: "design-system",
                    // The gallery is large and rarely opened: load it on demand.
                    lazy: async () => {
                      const { DesignSystemPage } =
                        await import("../pages/design-system/DesignSystemPage");
                      return { Component: DesignSystemPage };
                    },
                  },
                  {
                    element: <RequirePermission permission="profiles.manage" />,
                    children: [{ path: "account/profiles", element: <ProfilesPage /> }],
                  },
                  {
                    element: <RequirePermission permission="sessions.own" />,
                    children: [{ path: "account/devices", element: <DevicesPage /> }],
                  },
                  {
                    element: <RequirePermission permission="users.read" />,
                    children: [
                      { path: "users", element: <UsersPage /> },
                      { path: "users/:userId", element: <UserPage /> },
                    ],
                  },
                  {
                    element: <RequirePermission permission="settings.manage" />,
                    children: [{ path: "settings", element: <SettingsPage /> }],
                  },
                  { path: "*", element: <NotFoundPage /> },
                ],
              },
            ],
          },
        ],
      },
    ],
  },
];
