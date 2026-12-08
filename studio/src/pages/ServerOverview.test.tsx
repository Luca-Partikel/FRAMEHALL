import { QueryClient } from "@tanstack/react-query";
import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { expectNoAxeViolations } from "../test/axe";
import { healthyCore, json, mockCore, problem, systemInfo } from "../test/core-mock";
import { renderWithApi } from "../test/render";
import { ServerOverview } from "./ServerOverview";

describe("ServerOverview", () => {
  it("shows the server, its version and every readiness check", async () => {
    mockCore(healthyCore);
    const { container } = renderWithApi(<ServerOverview />);

    expect(await screen.findByRole("heading", { level: 3, name: "Living room" })).toBeVisible();
    expect(screen.getByText("FRAMEHALL Core 0.1.0 · API v1")).toBeVisible();
    expect(screen.getByText("Ready")).toBeVisible();

    const checks = within(screen.getByRole("list", { name: "Readiness checks" }));
    const items = checks.getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual([
      "DatabaseWorking",
      "Cache and eventsWorking",
      "Database schemaWorking",
    ]);
    await expectNoAxeViolations(container);
  });

  it("names the failing check when the server needs attention", async () => {
    mockCore({
      "GET /api/v1/system/info": () => json(systemInfo),
      "GET /health/ready": () =>
        json(
          {
            status: "not_ready",
            checks: {
              database: { status: "ok" },
              redis: { status: "error", detail: "Connection refused" },
              migrations: { status: "ok" },
            },
          },
          503,
        ),
    });
    renderWithApi(<ServerOverview />);

    expect(await screen.findByText("Needs attention")).toBeVisible();
    expect(screen.getByText("Not working (Connection refused)")).toBeVisible();
  });

  it("explains an unreachable server and recovers when asked to try again", async () => {
    const user = userEvent.setup();
    mockCore({});
    const { container } = renderWithApi(<ServerOverview />);

    expect(
      await screen.findByRole("heading", { level: 3, name: "Studio cannot reach the server" }),
    ).toBeVisible();
    expect(screen.queryByText(/Error code/)).not.toBeInTheDocument();
    await expectNoAxeViolations(container);

    mockCore(healthyCore);
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { level: 3, name: "Living room" })).toBeVisible();
  });

  it("keeps the explanation on screen while it checks again", async () => {
    const user = userEvent.setup();
    mockCore({});
    renderWithApi(<ServerOverview />);
    const heading = await screen.findByRole("heading", {
      level: 3,
      name: "Studio cannot reach the server",
    });

    // A re-check that has not answered yet.
    mockCore({
      "GET /api/v1/system/info": () => new Promise<Response>(() => undefined),
      "GET /health/ready": () => new Promise<Response>(() => undefined),
    });
    await user.click(screen.getByRole("button", { name: "Try again" }));

    expect(heading).toBeVisible();
    expect(screen.queryByText("Loading server status")).not.toBeInTheDocument();
    expect(await screen.findByRole("progressbar", { name: "Trying again" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
  });

  it("shows Core's error code for server errors", async () => {
    mockCore({
      "GET /api/v1/system/info": () => problem(500, "internal_error"),
      "GET /health/ready": () => json({ status: "ready", checks: {} }),
    });
    renderWithApi(<ServerOverview />);

    expect(
      await screen.findByRole("heading", { level: 3, name: "The server ran into a problem" }),
    ).toBeVisible();
    expect(screen.getByText("Error code: internal_error")).toBeVisible();
  });

  it("keeps the last answer on screen, marked as out of date, when a re-check fails", async () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    mockCore(healthyCore);
    renderWithApi(<ServerOverview />, { queryClient });
    expect(await screen.findByRole("heading", { level: 3, name: "Living room" })).toBeVisible();

    mockCore({});
    await act(() => queryClient.refetchQueries());

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Studio cannot reach the server. The details below are from the last successful check.",
    );
    expect(screen.getByText("Unreachable")).toBeVisible();
    expect(screen.getByRole("heading", { level: 3, name: "Living room" })).toBeVisible();
  });
});
