import { describe, expect, it } from "vitest";

import { json, mockCore, problem } from "../test/core-mock";
import { ApiProblem, NetworkError, call, createApiClient } from "./client";

const api = () => createApiClient({ baseUrl: "http://studio.test" });

describe("call", () => {
  it("returns typed data", async () => {
    mockCore({
      "GET /api/v1/system/info": () =>
        json({ product: "FRAMEHALL", version: "1", api_version: "v1", server_name: "Den" }),
    });
    const info = await call(() => api().GET("/api/v1/system/info"));
    expect(info.server_name).toBe("Den");
  });

  it("throws ApiProblem with Core's code for error responses", async () => {
    mockCore({
      "GET /api/v1/system/info": () =>
        problem(503, "service_unavailable", {}, { "X-Request-ID": "r-9" }),
    });
    const error: unknown = await call(() => api().GET("/api/v1/system/info")).catch(
      (e: unknown) => e,
    );
    expect(error).toBeInstanceOf(ApiProblem);
    expect(error).toMatchObject({ status: 503, code: "service_unavailable", requestId: "r-9" });
  });

  it("throws NetworkError when Core cannot be reached", async () => {
    mockCore({});
    await expect(call(() => api().GET("/api/v1/system/info"))).rejects.toBeInstanceOf(NetworkError);
  });

  it("treats proxy error pages and non-JSON answers as an unreachable server", async () => {
    mockCore({
      "GET /api/v1/system/info": () => new Response("<html>gateway</html>", { status: 502 }),
    });
    await expect(call(() => api().GET("/api/v1/system/info"))).rejects.toBeInstanceOf(NetworkError);

    mockCore({
      "GET /api/v1/system/info": () =>
        new Response("<!doctype html><html></html>", { headers: { "Content-Type": "text/html" } }),
    });
    await expect(call(() => api().GET("/api/v1/system/info"))).rejects.toBeInstanceOf(NetworkError);
  });

  it("lets cancellations through unchanged", async () => {
    mockCore({ "GET /api/v1/system/info": () => json({}) });
    const controller = new AbortController();
    controller.abort();
    await expect(
      call(() => api().GET("/api/v1/system/info", { signal: controller.signal })),
    ).rejects.toMatchObject({ name: "AbortError" });
  });

  it("sends same-origin credentials and asks for JSON", async () => {
    const fetchMock = mockCore({ "GET /health/live": () => json({ status: "ok" }) });
    await call(() => api().GET("/health/live"));
    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(request.credentials).toBe("same-origin");
    expect(request.headers.get("Accept")).toBe("application/json");
  });
});
