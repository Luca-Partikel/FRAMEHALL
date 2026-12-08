import { describe, expect, it } from "vitest";

import {
  cornersPath,
  focusAmount,
  layoutHall,
  type Measured,
  panelPlace,
  R,
  type SceneState,
  T,
  tileAt,
} from "./scene";

const measured: Measured = { heading: 90, actions: 44, lockup: 140, name: 36, status: 0 };

function state(overrides: Partial<SceneState> = {}): SceneState {
  return {
    t0: T.t0,
    tilesAt: T.t0 + R.tiles,
    settled: false,
    reduced: false,
    focus: 0,
    previousFocus: 0,
    focusAt: -Infinity,
    opening: null,
    openAt: Infinity,
    ...overrides,
  };
}

describe("hall layout", () => {
  it("places the profiles as specified for a 1920 × 1080 screen", () => {
    const layout = layoutHall(1920, 1080, 4, measured);
    expect(layout.orientation).toBe("landscape");
    expect(layout.columns).toBe(4);
    expect(layout.tiles.map((tile) => tile.x)).toEqual([160, 458, 756, 1054]);
    expect(layout.tiles[0]).toMatchObject({ w: 250, h: 340 });
    // Names 42 px under the profiles, clear of the focused one's frame.
    const first = layout.tiles[0];
    expect(layout.names[0]?.y).toBe((first?.y ?? 0) + 340 + 42);
    // The doorway of the intro's last frame (968, 198 to 1154, 618).
    expect(layout.door.x).toBeCloseTo(968, 0);
    expect(layout.door.y).toBeCloseTo(198, 0);
    expect(layout.door.w).toBeCloseTo(186, 0);
    expect(layout.door.h).toBeCloseTo(420, 0);
    expect(layout.headingSize).toBe(72);
  });

  it("uses two columns on a phone and lets many profiles scroll", () => {
    const layout = layoutHall(390, 844, 4, measured);
    expect(layout.orientation).toBe("portrait");
    expect(layout.columns).toBe(2);
    expect(layout.tiles[0]).toMatchObject({ x: 24, w: 160, h: 200 });
    expect(layout.contentHeight).toBe(844);

    const crowded = layoutHall(390, 844, 12, measured);
    expect(crowded.contentHeight).toBeGreaterThan(844);
  });

  it("keeps text readable on small screens", () => {
    const layout = layoutHall(1024, 600, 3, measured);
    expect(layout.headingSize).toBe(40);
    expect(layout.nameSize).toBe(16);
  });

  it("fits a row to the screen width", () => {
    const layout = layoutHall(1280, 720, 9, measured);
    const right = Math.max(...layout.tiles.map((tile) => tile.x + tile.w));
    expect(right).toBeLessThanOrEqual(1280 - layout.left);
    expect(layout.tiles.length).toBe(9);
  });
});

describe("PIN entry placement", () => {
  it("sits right of the profile, or left of it near the screen edge", () => {
    const layout = layoutHall(1920, 1080, 4, measured);
    const first = panelPlace(layout, 0);
    expect(first.side).toBe("right");
    expect(first.x).toBeGreaterThan(160 + 250 * 1.04 + 14);
    expect(first.y).toBe(layout.tiles[0]?.y);

    const narrow = layoutHall(1280, 720, 6, measured);
    const last = panelPlace(narrow, 4);
    expect(last.side).toBe("left");
    expect(last.x + last.w).toBeLessThan(narrow.tiles[4]?.x ?? 0);
  });

  it("uses the other column of the row on a phone", () => {
    const layout = layoutHall(390, 844, 3, measured);
    expect(panelPlace(layout, 0)).toMatchObject({ side: "right", x: layout.tiles[1]?.x, w: 160 });
    expect(panelPlace(layout, 1)).toMatchObject({ side: "left", x: 24 });
    expect(panelPlace(layout, 2)).toMatchObject({ side: "right", y: layout.tiles[2]?.y });
  });
});

describe("hall motion", () => {
  const layout = layoutHall(1920, 1080, 3, measured);

  it("moves a profile from the doorway to its place", () => {
    const s = state();
    const before = tileAt(layout, s, 1, s.tilesAt);
    expect(before.departed).toBe(false);
    expect(before.rect.w).toBeLessThan(layout.door.w * 1.2);

    const after = tileAt(layout, s, 1, s.tilesAt + R.tileStagger + R.tileDur);
    expect(after.p).toBe(1);
    expect(after.rect).toEqual(layout.tiles[1]);
  });

  it("puts profiles in place at once with reduced motion", () => {
    const s = state({ reduced: true, tilesAt: T.t0 });
    expect(tileAt(layout, s, 2, T.t0).rect).toEqual(layout.tiles[2]);
  });

  it("glides the focus from one profile to the next", () => {
    const s = state({ focus: 1, previousFocus: 0, focusAt: 10_000 });
    expect(focusAmount(s, 1, 10_000)).toBe(0);
    expect(focusAmount(s, 0, 10_000)).toBe(1);
    expect(focusAmount(s, 1, 10_400)).toBe(1);
    expect(focusAmount(s, 0, 10_400)).toBe(0);
  });

  it("draws four corners that never cross", () => {
    expect(cornersPath({ x: 0, y: 0, w: 100, h: 40 }, 30)).toBe(
      "M0 20V0H20M80 0H100V20M100 20V40H80M20 40H0V20",
    );
  });
});
