// The profile hall's motion, ported from the approved spec
// (design/profile-transition/README.md): the logo's frame corners fly onto the lit doorway,
// the profiles come out of it, and the corners stay as the current profile's frame.
// Everything is a pure function of the time since the intro video started.

/** Intro timeline in ms; 0 is the moment the intro video and the start sound begin. */
export const T = {
  /** The video holds its last frame from here. */
  videoEnd: 3833,
  lockupIn: 3250,
  lockupInDur: 900,
  /** The transition starts, after the whispered name. */
  t0: 5000,
};

/** Transition timeline in ms, relative to `T.t0`. */
export const R = {
  wordOut: 0,
  wordOutDur: 240,
  fly: 80,
  flyDur: 720,
  lock: 800,
  lockDur: 200,
  push: 1100,
  pushDur: 1400,
  scrim: 1100,
  scrimDur: 900,
  dim: 1150,
  dimDur: 750,
  tiles: 1150,
  tileStagger: 70,
  tileDur: 820,
  heading: 1700,
  headingDur: 400,
  focusIn: 1800,
  focusInDur: 300,
  names: 1850,
  nameStagger: 50,
  nameDur: 360,
  actions: 2050,
  actionsDur: 360,
};

export const FOCUS_MS = 260;
/** Opening a profile: the others leave, its tile grows to the screen, then Studio fades in. */
export const OPEN = { othersOut: 140, delay: 40, grow: 640, frameOut: 420, fade: 480 };
/** With reduced motion the picker cross-fades in. */
export const REDUCED_FADE_MS = 360;
const PUSH_SCALE = 1.12;
const SCRIM_MAX = 0.9;
const DOOR_DIM_MAX = 0.94;

// Easing --------------------------------------------------------------------------------

function bezier(x1: number, y1: number, x2: number, y2: number) {
  const x = (t: number) => ((1 - 3 * x2 + 3 * x1) * t + (3 * x2 - 6 * x1)) * t * t + 3 * x1 * t;
  const y = (t: number) => ((1 - 3 * y2 + 3 * y1) * t + (3 * y2 - 6 * y1)) * t * t + 3 * y1 * t;
  return (input: number) => {
    if (input <= 0) return 0;
    if (input >= 1) return 1;
    let lo = 0;
    let hi = 1;
    for (let i = 0; i < 28; i++) {
      const mid = (lo + hi) / 2;
      if (x(mid) < input) lo = mid;
      else hi = mid;
    }
    return y((lo + hi) / 2);
  };
}

/** The design system's curves (`--ease-*`) plus the two the transition adds. */
export const ease = {
  standard: bezier(0.2, 0, 0, 1),
  enter: bezier(0.05, 0.7, 0.1, 1),
  exit: bezier(0.3, 0, 0.8, 0.15),
  /** The frame's flight: leaves fast, lands softly. */
  travel: bezier(0.55, 0, 0.1, 1),
  /** A profile's door opening to the screen. */
  open: bezier(0.65, 0, 0.35, 1),
};

export const clamp01 = (value: number) => Math.max(0, Math.min(1, value));
export const progress = (t: number, start: number, duration: number, curve = ease.standard) =>
  curve(clamp01((t - start) / duration));
export const lerp = (a: number, b: number, p: number) => a + (b - a) * p;

// Geometry ------------------------------------------------------------------------------

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export const lerpRect = (a: Rect, b: Rect, p: number): Rect => ({
  x: lerp(a.x, b.x, p),
  y: lerp(a.y, b.y, p),
  w: lerp(a.w, b.w, p),
  h: lerp(a.h, b.h, p),
});
export const inflate = (r: Rect, d: number): Rect => ({
  x: r.x - d,
  y: r.y - d,
  w: r.w + 2 * d,
  h: r.h + 2 * d,
});
export const scaleRect = (r: Rect, s: number): Rect => ({
  x: r.x + (r.w * (1 - s)) / 2,
  y: r.y + (r.h * (1 - s)) / 2,
  w: r.w * s,
  h: r.h * s,
});

/** The four frame corners around `r`, each with arms of length `arm`, as an SVG path. */
export function cornersPath(r: Rect, arm: number): string {
  const { x, y, w, h } = r;
  const a = Math.max(0, Math.min(arm, w / 2, h / 2));
  return [
    `M${x} ${y + a}V${y}H${x + a}`,
    `M${x + w - a} ${y}H${x + w}V${y + a}`,
    `M${x + w} ${y + h - a}V${y + h}H${x + w - a}`,
    `M${x + a} ${y + h}H${x}V${y + h - a}`,
  ].join("");
}

export type Orientation = "landscape" | "portrait";

/** The doorway in the intro's last frame, as fractions of the image (x0, y0, x1, y1). */
export const DOORWAY: Record<Orientation, readonly [number, number, number, number]> = {
  landscape: [0.5042, 0.1833, 0.601, 0.5722],
  portrait: [0.5074, 0.3448, 0.6796, 0.5969],
};
const IMAGE: Record<Orientation, { w: number; h: number }> = {
  landscape: { w: 1920, h: 1080 },
  portrait: { w: 1080, h: 1920 },
};

export interface Layout {
  width: number;
  height: number;
  /** Scale unit: 1 at the reference size (1920 × 1080 wide, 390 × 844 tall). */
  u: number;
  orientation: Orientation;
  /** Where the hall image sits (aspect fill). */
  cover: Rect;
  /** The doorway on screen before the push-in. */
  door: Rect;
  /** The doorway relative to the hall image's box. */
  doorInImage: Rect;
  columns: number;
  /** Space between profiles in a row. */
  gap: number;
  tiles: Rect[];
  names: { x: number; y: number }[];
  headingTop: number;
  /** Top of the profiles (or of the status shown in their place). */
  gridTop: number;
  actionsTop: number;
  left: number;
  /** Height of the content (more than the viewport when the profiles do not fit). */
  contentHeight: number;
  tileRadius: number;
  initialSize: number;
  headingSize: number;
  nameSize: number;
  focusScale: number;
  stroke: number;
  doorArm: number;
  tileArm: number;
  doorPad: number;
  flyPad: number;
  tilePad: number;
  /** The lockup (mark, wordmark, tagline) during the intro. */
  lockup: {
    left: number;
    centreY: number;
    mark: number;
    gap: number;
    word: number;
    tag: number;
    tagGap: number;
  };
  /** The mark's corners inside the lockup: where the frame starts. */
  mark: Rect;
  markArm: number;
  markStroke: number;
}

export interface Measured {
  /** Height of the heading block (heading and any alert under it). */
  heading: number;
  /** Height of the actions row under the profiles. */
  actions: number;
  /** Height of the lockup. */
  lockup: number;
  /** Height of a name line (name and state). */
  name: number;
  /** Height of what shows in place of the profiles when there are none (loading, error). */
  status: number;
}

/** Positions for `count` profiles in a `width` × `height` viewport. */
export function layoutHall(width: number, height: number, count: number, measured: Measured) {
  const orientation: Orientation = height > width ? "portrait" : "landscape";
  const image = IMAGE[orientation];
  const s = Math.max(width / image.w, height / image.h);
  const cover = {
    x: (width - image.w * s) / 2,
    y: (height - image.h * s) / 2,
    w: image.w * s,
    h: image.h * s,
  };
  const [dx0, dy0, dx1, dy1] = DOORWAY[orientation];
  const doorInImage = {
    x: dx0 * cover.w,
    y: dy0 * cover.h,
    w: (dx1 - dx0) * cover.w,
    h: (dy1 - dy0) * cover.h,
  };
  const door = { ...doorInImage, x: cover.x + doorInImage.x, y: cover.y + doorInImage.y };

  const wide = orientation === "landscape";
  const u = wide ? Math.min(width / 1920, height / 1080) : Math.min(width / 390, height / 844);
  // Text never shrinks below what stays readable on a laptop.
  const headingSize = Math.max(wide ? 40 : 32, (wide ? 72 : 36) * u);
  const nameSize = Math.max(16, (wide ? 30 : 17) * u);
  let tileW: number;
  let tileH: number;
  let gap: number;
  let left: number;
  let columns: number;
  if (wide) {
    tileW = 250 * u;
    tileH = 340 * u;
    gap = 48 * u;
    left = 160 * u;
    columns = Math.max(1, Math.min(count, Math.floor((width - 2 * left + gap) / (tileW + gap))));
  } else {
    const column = (width - 390 * u) / 2;
    const gutter = 24 * u;
    gap = 22 * u;
    tileW = (390 * u - 2 * gutter - gap) / 2;
    tileH = tileW * 1.25;
    left = column + gutter;
    columns = Math.min(2, Math.max(1, count));
  }
  const headGap = (wide ? 60 : 30) * u;
  // Clear of the focused profile: its scale and the frame around it.
  const nameGap = (wide ? 42 : 22) * u;
  const rowGap = (wide ? 48 : 26) * u;
  const actionsGap = (wide ? 56 : 30) * u;
  const rows = Math.max(1, Math.ceil(count / columns));
  const rowHeight = tileH + nameGap + measured.name;
  const gridH = count > 0 ? rows * rowHeight + (rows - 1) * rowGap : measured.status;
  const blockH = measured.heading + headGap + gridH + actionsGap + measured.actions;
  const safeTop = wide ? 32 : 59 * u;
  const safeBottom = wide ? 32 : 34 * u;
  const top = Math.max(safeTop, safeTop + (height - safeTop - safeBottom - blockH) / 2);
  const gridTop = top + measured.heading + headGap;
  const tiles: Rect[] = [];
  const names: { x: number; y: number }[] = [];
  for (let i = 0; i < count; i++) {
    const c = i % columns;
    const r = Math.floor(i / columns);
    const x = left + c * (tileW + gap);
    const y = gridTop + r * (rowHeight + rowGap);
    tiles.push({ x, y, w: tileW, h: tileH });
    names.push({ x, y: y + tileH + nameGap });
  }
  const actionsTop = gridTop + gridH + actionsGap;

  const lockup = wide
    ? {
        left: 134 * u,
        centreY: height / 2,
        mark: 84 * u,
        gap: 23 * u,
        word: 52 * u,
        tag: 30 * u,
        tagGap: 24 * u,
      }
    : {
        left: (width - 390 * u) / 2 + 28 * u,
        centreY: 0.12 * height + 20 * u,
        mark: 32 * u,
        gap: 9 * u,
        word: 20 * u,
        tag: 13 * u,
        tagGap: 9 * u,
      };
  // The mark is the first row of the lockup; its corners span 14 to 50 of its 64 units.
  const lockupTop = lockup.centreY - measured.lockup / 2;
  const mark = {
    x: lockup.left + (lockup.mark * 14) / 64,
    y: lockupTop + (lockup.mark * 14) / 64,
    w: (lockup.mark * 36) / 64,
    h: (lockup.mark * 36) / 64,
  };

  return {
    width,
    height,
    u,
    orientation,
    cover,
    door,
    doorInImage,
    columns,
    gap,
    tiles,
    names,
    headingTop: top,
    gridTop,
    actionsTop,
    left,
    contentHeight: Math.max(height, actionsTop + measured.actions + safeBottom),
    tileRadius: 6 * Math.max(u, 0.75),
    initialSize: tileH * 0.4,
    headingSize,
    nameSize,
    focusScale: wide ? 1.08 : 1.03,
    stroke: Math.max(2, (wide ? 4 : 3) * u),
    doorArm: (wide ? 34 : 18) * u,
    tileArm: (wide ? 32 : 20) * u,
    doorPad: (wide ? 6 : 4) * u,
    flyPad: (wide ? 18 : 10) * u,
    tilePad: (wide ? 14 : 7) * u,
    lockup,
    mark,
    markArm: (lockup.mark * 10) / 64,
    markStroke: (lockup.mark * 4) / 64,
  } satisfies Layout;
}

// Timeline state ------------------------------------------------------------------------

export interface SceneState {
  /** When the transition starts; the intro runs before it. */
  t0: number;
  /** When the profiles leave the doorway (`t0 + R.tiles`, or later if they loaded late). */
  tilesAt: number;
  /** Without the intro the hall starts pushed in and dimmed. */
  settled: boolean;
  reduced: boolean;
  focus: number;
  previousFocus: number;
  focusAt: number;
  /** The profile being opened, or "door" when the doorway itself opens (one profile). */
  opening: number | "door" | null;
  openAt: number;
}

export function hallScale(state: SceneState, t: number): number {
  if (state.reduced) return 1;
  if (state.settled) return PUSH_SCALE;
  return lerp(1, PUSH_SCALE, progress(t, state.t0 + R.push, R.pushDur));
}

export function scrimOpacity(state: SceneState, t: number): number {
  if (state.settled) return SCRIM_MAX;
  if (state.reduced) return SCRIM_MAX * progress(t, state.t0, REDUCED_FADE_MS);
  return SCRIM_MAX * progress(t, state.t0 + R.scrim, R.scrimDur);
}

export function doorDimOpacity(state: SceneState, t: number): number {
  if (state.settled) return DOOR_DIM_MAX;
  if (state.reduced) return DOOR_DIM_MAX * progress(t, state.t0, REDUCED_FADE_MS);
  return DOOR_DIM_MAX * progress(t, state.t0 + R.dim, R.dimDur);
}

/** The doorway on screen at time t, following the hall's push-in. */
export function doorAt(layout: Layout, state: SceneState, t: number): Rect {
  const k = hallScale(state, t);
  const c = { x: layout.door.x + layout.door.w / 2, y: layout.door.y + layout.door.h / 2 };
  return {
    x: c.x + (layout.door.x - c.x) * k,
    y: c.y + (layout.door.y - c.y) * k,
    w: layout.door.w * k,
    h: layout.door.h * k,
  };
}

/** A profile's tile before the focus scale, and how far along its flight is. */
export function tileAt(layout: Layout, state: SceneState, i: number, t: number) {
  const target = layout.tiles[i] ?? layout.door;
  if (state.reduced) return { rect: target, p: 1, departed: t >= state.tilesAt };
  const departs = state.tilesAt + i * R.tileStagger;
  const from = doorAt(layout, state, departs);
  if (t < departs) return { rect: from, p: 0, departed: false };
  const p = progress(t, departs, R.tileDur, ease.enter);
  return { rect: lerpRect(from, target, p), p, departed: true };
}

/** How much of the focus look (scale, shadow, bright name) profile i has at time t. */
export function focusAmount(state: SceneState, i: number, t: number): number {
  const moved = progress(t, state.focusAt, FOCUS_MS);
  let amount = 0;
  if (i === state.focus) amount = state.focus === state.previousFocus ? 1 : moved;
  else if (i === state.previousFocus) amount = 1 - moved;
  if (state.reduced) return amount;
  return amount * progress(t, state.tilesAt - R.tiles + R.focusIn, R.focusInDur);
}

/** Offset of a later element (heading, names, actions) against the profiles' departure. */
export const after = (state: SceneState, relative: number) => state.tilesAt - R.tiles + relative;

// The PIN entry beside a profile --------------------------------------------------------

/** How long the other profiles take to step back when a PIN entry opens or closes. */
export const PANEL_MS = 220;
/** How far the other profiles step back while a PIN is entered. */
export const PANEL_DIM = 0.7;

/**
 * Where the PIN entry sits beside profile `index`: right of it, else left of it, else under
 * it. Tall screens use the other column of the profile's row.
 */
export function panelPlace(
  layout: Layout,
  index: number,
): Rect & { side: "right" | "left" | "below" } {
  const tile = layout.tiles[index] ?? layout.tiles[0] ?? layout.door;
  if (layout.orientation === "portrait") {
    const first = index % layout.columns === 0;
    const x = first ? tile.x + tile.w + layout.gap : layout.left;
    return { x, y: tile.y, w: tile.w, h: tile.h, side: first ? "right" : "left" };
  }
  // Clear of the focused profile's scale and frame.
  const reach =
    (tile.w * (layout.focusScale - 1)) / 2 + layout.tilePad + 32 * Math.max(layout.u, 0.75);
  const w = Math.min(360, Math.max(288, tile.w * 1.4));
  const right = tile.x + tile.w + reach;
  if (right + w <= layout.width - layout.left / 2)
    return { x: right, y: tile.y, w, h: tile.h, side: "right" };
  const left = tile.x - reach - w;
  if (left >= layout.left / 2) return { x: left, y: tile.y, w, h: tile.h, side: "left" };
  return { x: tile.x, y: tile.y + tile.h + reach, w, h: tile.h, side: "below" };
}
