import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderRoutes } from "../test/render";
import { routes } from "./routes";

describe("routes", () => {
  it("renders the start page at /", async () => {
    renderRoutes(routes, "/");
    expect(await screen.findByRole("heading", { level: 1, name: "FRAMEHALL" })).toBeVisible();
  });

  it("renders a not-found page for unknown paths", async () => {
    renderRoutes(routes, "/does-not-exist");
    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeVisible();
    expect(screen.getByRole("link", { name: "Go to the start page" })).toHaveAttribute("href", "/");
  });
});
