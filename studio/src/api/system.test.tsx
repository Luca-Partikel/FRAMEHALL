import { renderHook, waitFor } from "@testing-library/react";
import { type ReactNode } from "react";
import { describe, expect, it } from "vitest";

import { json, mockCore, problem, ready, systemInfo } from "../test/core-mock";
import { ApiProvider } from "./ApiProvider";
import { ApiProblem, NetworkError } from "./client";
import { useReadiness, useSystemInfo } from "./system";

function wrapper({ children }: { children: ReactNode }) {
  return <ApiProvider>{children}</ApiProvider>;
}

const notReady = {
  status: "not_ready",
  checks: {
    database: { status: "ok" },
    redis: { status: "error", detail: "Connection refused" },
    migrations: { status: "ok" },
  },
} as const;

describe("useSystemInfo", () => {
  it("returns the server's name and versions", async () => {
    mockCore({ "GET /api/v1/system/info": () => json(systemInfo) });
    const { result } = renderHook(() => useSystemInfo(), { wrapper });
    await waitFor(() => {
      expect(result.current.data).toEqual(systemInfo);
    });
  });
});

describe("useReadiness", () => {
  it("returns the readiness document when Core is ready", async () => {
    mockCore({ "GET /health/ready": () => json(ready) });
    const { result } = renderHook(() => useReadiness(), { wrapper });
    await waitFor(() => {
      expect(result.current.data?.status).toBe("ready");
    });
  });

  it("treats a 503 with a readiness document as an answer, not an error", async () => {
    mockCore({ "GET /health/ready": () => json(notReady, 503) });
    const { result } = renderHook(() => useReadiness(), { wrapper });
    await waitFor(() => {
      expect(result.current.isSuccess).toBe(true);
    });
    expect(result.current.data).toEqual(notReady);
  });

  it("reports other 503 answers as problems", async () => {
    mockCore({ "GET /health/ready": () => problem(503, "service_unavailable") });
    const { result } = renderHook(() => useReadiness(), { wrapper });
    await waitFor(() => {
      expect(result.current.isError).toBe(true);
    });
    expect(result.current.error).toBeInstanceOf(ApiProblem);
    expect(result.current.error).toMatchObject({ status: 503, code: "service_unavailable" });
  });

  it("reports an unreachable server as a network error", async () => {
    mockCore({});
    const { result } = renderHook(() => useReadiness(), { wrapper });
    await waitFor(() => {
      expect(result.current.isError).toBe(true);
    });
    expect(result.current.error).toBeInstanceOf(NetworkError);
  });
});
