import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { expectNoAxeViolations } from "../test/axe";
import { renderWithRouter } from "../test/render";
import { BackdropCard } from "./BackdropCard";
import { Badge } from "./Badge";
import { Hero } from "./Hero";
import { PosterCard } from "./PosterCard";
import { WatchProgress } from "./WatchProgress";

describe("PosterCard", () => {
  it("is a link named by its title, subtitle and progress", async () => {
    const { container } = renderWithRouter(
      <PosterCard
        href="/movies/1"
        title="Meridian"
        subtitle="2024"
        imageSrc="/poster.jpg"
        progress={0.62}
        badge={<Badge>4K</Badge>}
      />,
    );
    const link = await screen.findByRole("link");
    expect(link).toHaveAttribute("href", "/movies/1");
    expect(link).toHaveAccessibleName(expect.stringContaining("Meridian") as string);
    expect(link).toHaveTextContent("62% watched");
    await expectNoAxeViolations(container);
  });

  it("shows a skeleton while loading, then the image", async () => {
    const { container } = renderWithRouter(
      <PosterCard href="/movies/1" title="Meridian" imageSrc="/poster.jpg" />,
    );
    await screen.findByRole("link");
    const frame = container.querySelector("[data-state]");
    const image = container.querySelector("img");
    expect(frame).toHaveAttribute("data-state", "loading");
    expect(image).toHaveAttribute("alt", "");

    if (!image) throw new Error("The artwork image was not rendered");
    fireEvent.load(image);
    expect(frame).toHaveAttribute("data-state", "loaded");
  });

  it("falls back to the title when the image fails or is missing", async () => {
    const { container } = renderWithRouter(
      <>
        <PosterCard href="/a" title="Broken" imageSrc="/broken.jpg" />
        <PosterCard href="/b" title="Missing" />
      </>,
    );
    await screen.findAllByRole("link");
    const image = container.querySelector("img");
    if (!image) throw new Error("The artwork image was not rendered");
    fireEvent.error(image);

    const frames = container.querySelectorAll("[data-state]");
    expect([...frames].map((f) => f.getAttribute("data-state"))).toEqual(["failed", "failed"]);
    expect(container.querySelectorAll("img")).toHaveLength(0);
  });
});

describe("BackdropCard", () => {
  it("is a link with title and metadata", async () => {
    const { container } = renderWithRouter(
      <BackdropCard href="/episodes/4" title="Glass Harbour" meta="S2 · E4" progress={0.35} />,
    );
    const link = await screen.findByRole("link");
    expect(link).toHaveTextContent("Glass Harbour");
    expect(link).toHaveTextContent("S2 · E4");
    expect(link).toHaveTextContent("35% watched");
    await expectNoAxeViolations(container);
  });
});

describe("WatchProgress", () => {
  it("clamps values to 0–100 %", async () => {
    const { container } = renderWithRouter(
      <>
        <WatchProgress value={-1} />
        <WatchProgress value={2} />
      </>,
    );
    await screen.findByText("0% watched");
    expect(screen.getByText("100% watched")).toBeInTheDocument();
    expect(container.querySelectorAll("[style]")[1]).toHaveStyle({ width: "100%" });
  });
});

describe("Hero", () => {
  it("renders the title as the requested heading level with its actions", async () => {
    const { container } = renderWithRouter(
      <Hero
        title="Meridian"
        eyebrow="Featured"
        description="A lighthouse keeper records the last summer."
        headingLevel={2}
        actions={<button type="button">Play</button>}
      />,
    );
    expect(await screen.findByRole("heading", { level: 2, name: "Meridian" })).toBeVisible();
    expect(screen.getByRole("region", { name: "Meridian" })).toContainElement(
      screen.getByRole("button", { name: "Play" }),
    );
    await expectNoAxeViolations(container);
  });
});
