import { useReadiness, useSystemInfo } from "../api/system";
import type { Readiness } from "../api/types";
import { useStickyError } from "../api/use-sticky-error";

export type ServerState = "checking" | "online" | "degraded" | "unreachable";

export interface ServerSummary {
  state: ServerState;
  /** Display name from Core; undefined until known. */
  name: string | undefined;
  readiness: Readiness | undefined;
}

/** Combines system info and readiness into one state for status indicators. */
export function useServerSummary(): ServerSummary {
  const info = useSystemInfo();
  const readiness = useReadiness();
  const name = info.data?.server_name;

  const infoError = useStickyError(info);
  const readinessError = useStickyError(readiness);

  let state: ServerState = "checking";
  // The latest answer wins: a failed re-check marks the server unreachable even with old
  // data, and an unreachable server stays "unreachable" while Studio checks again.
  if (infoError !== null || readinessError !== null) state = "unreachable";
  else if (readiness.data) state = readiness.data.status === "ready" ? "online" : "degraded";

  return { state, name, readiness: readiness.data };
}

export const serverStateLabels: Record<ServerState, string> = {
  checking: "Checking",
  online: "Online",
  degraded: "Needs attention",
  unreachable: "Unreachable",
};

const checkLabels: Record<string, string> = {
  database: "Database",
  redis: "Cache and events",
  migrations: "Database schema",
};

/** A readable name for a readiness check reported by Core. */
export function checkLabel(name: string): string {
  return checkLabels[name] ?? name.charAt(0).toUpperCase() + name.slice(1).replaceAll("_", " ");
}
