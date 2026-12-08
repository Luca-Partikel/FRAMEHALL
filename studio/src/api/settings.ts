import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApi } from "./api-context";
import { call } from "./client";
import { type Role } from "./permissions";
import { ApiProblem } from "./problem";
import type { components } from "./schema";
import { systemKeys } from "./system";

export type ServerSettings = components["schemas"]["SettingsOut"];
export type SettingsChanges = components["schemas"]["SettingsChanges"];

/** Every account role, from most to least privileged (Core's order for `download_roles`). */
export const ROLES: readonly Role[] = ["superadmin", "admin", "user", "child"];

/** Core's limit for the server name (docs/API.md, server settings). */
export const SERVER_NAME_MAX = 100;

/** The name as Core stores it: spaces trimmed and collapsed. */
export function normalServerName(name: string): string {
  return name.trim().replace(/\s+/g, " ");
}

export const settingsKeys = {
  all: ["settings"] as const,
};

/** The server settings (ADMIN and SUPERADMIN). */
export function useServerSettings(options: { enabled?: boolean } = {}) {
  const api = useApi();
  return useQuery({
    queryKey: settingsKeys.all,
    queryFn: ({ signal }) => call(() => api.GET("/api/v1/settings", { signal })),
    enabled: options.enabled ?? true,
  });
}

export interface SettingsChange {
  /** The `version` the change is based on. */
  version: number;
  /** Only the settings that change; `null` returns one to its default. */
  settings: SettingsChanges;
}

/**
 * Changes server settings. When someone else changed them since they were loaded, Core
 * answers `409 settings_version_conflict`: the settings are loaded again, and the person
 * makes the change on the current values.
 */
export function useChangeSettings() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (change: SettingsChange) =>
      call(() => api.PATCH("/api/v1/settings", { body: change })),
    onSuccess: async (settings) => {
      queryClient.setQueryData(settingsKeys.all, settings);
      // The server name is part of the public server information.
      await queryClient.invalidateQueries({ queryKey: systemKeys.info });
    },
    onError: async (error) => {
      if (error instanceof ApiProblem && error.code === "settings_version_conflict") {
        await queryClient.invalidateQueries({ queryKey: settingsKeys.all });
      }
    },
  });
}

/**
 * The settings that differ from the loaded ones, or `undefined` when nothing changed. A
 * value equal to its default returns the setting to the default, so a later change of the
 * server's configuration applies again.
 */
export function settingsChanges(
  loaded: ServerSettings,
  serverName: string,
  downloadRoles: readonly string[],
): SettingsChanges | undefined {
  const changes: SettingsChanges = {};

  const name = normalServerName(serverName);
  if (name !== loaded.settings.server_name) {
    changes.server_name = name === loaded.defaults.server_name ? null : name;
  }

  const roles = ROLES.filter((role) => downloadRoles.includes(role));
  const sameRoles = (a: readonly Role[], b: readonly Role[]) =>
    a.length === b.length && a.every((role, index) => role === b[index]);
  if (!sameRoles(roles, loaded.settings.download_roles)) {
    changes.download_roles = sameRoles(roles, loaded.defaults.download_roles) ? null : roles;
  }

  return Object.keys(changes).length > 0 ? changes : undefined;
}
