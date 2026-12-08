import { useQuery } from "@tanstack/react-query";

import { useApi } from "./api-context";
import { call, send } from "./client";
import { problemFromResponse } from "./problem";
import type { Readiness } from "./types";

export const systemKeys = {
  info: ["system", "info"] as const,
  readiness: ["health", "ready"] as const,
};

/** How often the shell re-checks server readiness while Studio is open. */
export const READINESS_INTERVAL_MS = 30_000;

/** Public server identification: name, version, API version. */
export function useSystemInfo() {
  const api = useApi();
  return useQuery({
    queryKey: systemKeys.info,
    queryFn: ({ signal }) => call(() => api.GET("/api/v1/system/info", { signal })),
    staleTime: 5 * 60_000,
  });
}

function isReadiness(value: unknown): value is Readiness {
  return (
    typeof value === "object" &&
    value !== null &&
    "status" in value &&
    "checks" in value &&
    typeof value.checks === "object"
  );
}

/**
 * Readiness of Core's dependencies. A 503 with a readiness document is a valid answer
 * ("not ready", with the failing checks), not an error.
 */
export function useReadiness() {
  const api = useApi();
  return useQuery({
    queryKey: systemKeys.readiness,
    queryFn: async ({ signal }): Promise<Readiness> => {
      const { data, error, response } = await send(() => api.GET("/health/ready", { signal }));
      if (data) return data;
      if (response.status === 503 && isReadiness(error)) return error;
      throw problemFromResponse(response, error);
    },
    refetchInterval: READINESS_INTERVAL_MS,
    staleTime: 10_000,
  });
}
