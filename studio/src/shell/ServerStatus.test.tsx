import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { healthyCore, json, mockCore, systemInfo } from "../test/core-mock";
import { renderWithApi } from "../test/render";
import { ServerStatus } from "./ServerStatus";
import { checkLabel } from "./server-state";

describe("ServerStatus", () => {
  it("shows the server name and that it is online", async () => {
    mockCore(healthyCore);
    renderWithApi(<ServerStatus />);
    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent("Online");
    });
    expect(await screen.findByText("Living room")).toBeVisible();
  });

  it("says when the server needs attention", async () => {
    mockCore({
      "GET /api/v1/system/info": () => json(systemInfo),
      "GET /health/ready": () =>
        json({ status: "not_ready", checks: { database: { status: "error" } } }, 503),
    });
    renderWithApi(<ServerStatus />);
    expect(await screen.findByText("Needs attention")).toBeVisible();
  });

  it("says when the server cannot be reached", async () => {
    mockCore({});
    renderWithApi(<ServerStatus />);
    expect(await screen.findByText("Unreachable")).toBeVisible();
    expect(screen.getByText("Not connected")).toBeVisible();
  });

  it("shows only a dot in the rail, with the full status for screen readers", async () => {
    mockCore(healthyCore);
    renderWithApi(<ServerStatus compact />);
    const status = await screen.findByRole("status");
    await screen.findByText("Server Living room: Online");
    expect(status).toHaveClass("sr-only");
  });
});

describe("checkLabel", () => {
  it("names known checks in plain words and tidies unknown ones", () => {
    expect(checkLabel("redis")).toBe("Cache and events");
    expect(checkLabel("media_storage")).toBe("Media storage");
  });
});
