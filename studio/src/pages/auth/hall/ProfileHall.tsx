import { Lock } from "lucide-react";
import {
  type ReactNode,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { Button as AriaButton } from "react-aria-components";
import { useTranslation } from "react-i18next";

import { intro as introMedia } from "../../../brand/assets";
import { revealApp } from "../../../brand/start";
import { playStartSound } from "../../../brand/start-sound";
import { Button } from "../../../design-system/Button";
import { cx } from "../../../design-system/cx";
import { avatarTone } from "../../../design-system/profile-tone";
import { useMediaQuery } from "../../../shell/use-media-query";
import {
  clamp01,
  cornersPath,
  doorAt,
  doorDimOpacity,
  DOORWAY,
  ease,
  FOCUS_MS,
  focusAmount,
  hallScale,
  inflate,
  type Layout,
  layoutHall,
  lerp,
  lerpRect,
  type Measured,
  OPEN,
  type Orientation,
  PANEL_DIM,
  PANEL_MS,
  panelPlace,
  progress,
  R,
  type Rect,
  REDUCED_FADE_MS,
  scaleRect,
  type SceneState,
  scrimOpacity,
  T,
  tileAt,
} from "./scene";

/** Gives up on an intro video that has not started by then: the still image plays instead. */
const START_TIMEOUT_MS = 2500;
/** A loading status shows only when loading takes longer than this. */
const LOADING_GRACE_MS = 600;
/** The opened door's corners stop this far inside the screen edges (at the reference size). */
const OPEN_INSET = 24;

export interface HallProfile {
  id: string;
  name: string;
  /** The tile's accessible name, e.g. "Kids, PIN protected". */
  label: string;
  /** Shows a lock after the name. */
  pin: boolean;
  /** The profile picture's address; the initial shows without one. */
  picture?: string | null;
  /** A short state under the name. */
  note?: { text: string; tone: "accent" | "warning" };
}

export interface ProfileHallProps {
  /** Undefined while the profiles load, or while the only profile opens by itself. */
  profiles: HallProfile[] | undefined;
  /** The profile the frame starts on. */
  initialFocus: number;
  /** Play the intro (video, lockup, the corners' flight). Read once, when the hall mounts. */
  intro: boolean;
  heading: string;
  context?: string;
  /** Shown under the heading, e.g. a selection that failed. */
  alert?: ReactNode;
  /** Shown in place of the profiles while there are none; `delay` holds it back briefly. */
  status?: { content: ReactNode; delay: boolean };
  actions: ReactNode;
  onChoose: (index: number) => void;
  /** The profile whose door opens to the screen, "door" for the doorway itself, or null. */
  opening: number | "door" | null;
  /** Called once the opened door covers the screen. */
  onOpened: () => void;
  /**
   * A PIN entry (or the unlock with the account password) beside profile `index`: the frame
   * stays on that profile and the others step back until it closes.
   */
  panel?: { index: number; content: ReactNode } | null;
  /** Escape in the hall while a panel is open. */
  onPanelCancel?: () => void;
}

interface Elements {
  root: HTMLDivElement | null;
  hall: HTMLDivElement | null;
  still: HTMLImageElement | null;
  video: HTMLVideoElement | null;
  dim: HTMLDivElement | null;
  scrim: HTMLDivElement | null;
  main: HTMLElement | null;
  lockup: HTMLDivElement | null;
  skip: HTMLDivElement | null;
  headingBlock: HTMLDivElement | null;
  status: HTMLDivElement | null;
  actions: HTMLDivElement | null;
  frame: SVGSVGElement | null;
  framePath: SVGPathElement | null;
  door: HTMLSpanElement | null;
  panel: HTMLDivElement | null;
  tiles: (HTMLButtonElement | null)[];
  names: (HTMLDivElement | null)[];
}

/** Everything the animation frame reads and writes. Lives in a ref, outside React state. */
interface Runtime {
  el: Elements;
  layout: Layout | null;
  scene: SceneState;
  intro: boolean;
  count: number;
  /** performance.now() at t = 0; null until the intro video starts. */
  clock: number | null;
  /** When a status (loading, error) shows in place of the profiles. */
  statusAt: number;
  /** Scroll position when a door started to open (its target is the visible screen). */
  scrollTop: number;
  skipped: boolean;
  videoHidden: boolean;
  opened: boolean;
  stopSound: (() => void) | undefined;
  onOpened: () => void;
  onPanelCancel: (() => void) | undefined;
  /** The PIN entry: beside which profile (kept while it closes), since when, and where. */
  panel: { index: number | null; open: boolean; at: number; place: Rect; side: string };
}

/** The tile shows one letter, large: the first of the name. */
function initialOf(name: string): string {
  return (Array.from(name.trim())[0] ?? "?").toLocaleUpperCase();
}

const subscribeResize = (onChange: () => void) => {
  window.addEventListener("resize", onChange);
  return () => {
    window.removeEventListener("resize", onChange);
  };
};

function useViewport() {
  const width = useSyncExternalStore(
    subscribeResize,
    () => window.innerWidth,
    () => 1280,
  );
  const height = useSyncExternalStore(
    subscribeResize,
    () => window.innerHeight,
    () => 720,
  );
  return { width, height };
}

const time = (rt: Runtime) => (rt.clock === null ? 0 : performance.now() - rt.clock);

/** Heading, context and actions show with the profiles, or with a status in their place. */
const contentAt = (rt: Runtime) => Math.min(rt.scene.tilesAt, rt.statusAt);

/** The earliest moment profiles may leave the doorway. */
const earliest = (rt: Runtime) => rt.scene.t0 + (rt.scene.reduced ? 0 : R.tiles);

/** Until when something still moves (the animation frame stops after it). */
function busyUntil(rt: Runtime): number {
  const s = rt.scene;
  const last = Math.max(0, rt.count - 1);
  const ends = [
    rt.intro ? s.t0 + R.push + R.pushDur : 0,
    s.tilesAt + last * R.tileStagger + R.tileDur,
    s.tilesAt - R.tiles + R.names + last * R.nameStagger + R.nameDur,
    contentAt(rt) - R.tiles + R.actions + R.actionsDur,
    rt.statusAt + REDUCED_FADE_MS,
    s.focusAt + FOCUS_MS,
    rt.panel.index === null ? -Infinity : rt.panel.at + PANEL_MS,
    s.openAt + OPEN.delay + OPEN.grow + OPEN.fade,
  ];
  return Math.max(...ends.filter(Number.isFinite));
}

/** The doorway's light inside a box: the still image placed so its doorway fills the box. */
function placeDoorway(element: HTMLElement, box: Rect, orientation: Orientation) {
  const [x0, y0, x1, y1] = DOORWAY[orientation];
  const w = box.w / (x1 - x0);
  const h = box.h / (y1 - y0);
  element.style.backgroundSize = `${w}px ${h}px`;
  element.style.backgroundPosition = `${-x0 * w}px ${-y0 * h}px`;
}

const overlaps = (a: Rect, b: Rect) =>
  a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

function setRect(element: HTMLElement | SVGElement, r: Rect) {
  element.style.left = `${r.x}px`;
  element.style.top = `${r.y}px`;
  element.style.width = `${r.w}px`;
  element.style.height = `${r.h}px`;
}

/** Draws the hall at time t: one pure pass over the elements, as in the prototype. */
function paint(rt: Runtime, t: number) {
  const L = rt.layout;
  if (!L) return;
  const { el, scene: s } = rt;
  const reduced = s.reduced;
  const u = L.u;

  // The hall, its push-in and the doorway's light going out.
  const k = hallScale(s, t);
  if (el.hall) el.hall.style.transform = k === 1 ? "" : `scale(${k})`;
  if (el.scrim) el.scrim.style.opacity = String(scrimOpacity(s, t));
  if (el.dim) el.dim.style.opacity = String(doorDimOpacity(s, t));
  if (el.still) {
    // Until the video runs, the canvas shows: the still is the video's lit last frame.
    el.still.style.visibility = rt.intro && rt.clock === null && !reduced ? "hidden" : "visible";
  }
  if (el.video) el.video.style.visibility = rt.videoHidden ? "hidden" : "visible";

  // The lockup: in with the whispered name, out when the corners leave.
  const lockIn = progress(t, T.lockupIn, T.lockupInDur);
  const lockOut = progress(t, s.t0 + R.wordOut, R.wordOutDur, ease.exit);
  if (el.lockup) {
    el.lockup.style.opacity = String(lockIn * (1 - lockOut));
    el.lockup.style.transform = reduced ? "" : `translateX(${-12 * u * lockOut}px)`;
  }
  if (el.skip) el.skip.style.opacity = String(1 - lockOut);

  // Opening a door: the rest leaves, the door grows to the visible screen.
  const opening = s.opening;
  const othersOut = opening === null ? 0 : progress(t, s.openAt, OPEN.othersOut, ease.exit);
  const grow = opening === null ? 0 : progress(t, s.openAt + OPEN.delay, OPEN.grow, ease.open);
  const screen = { x: 0, y: rt.scrollTop, w: L.width, h: L.height };
  const shade = clamp01((grow - 0.15) / 0.6);

  // A PIN entry beside one profile: the others step back.
  const panel = rt.panel;
  const panelIn = panel.open
    ? progress(t, panel.at, PANEL_MS)
    : 1 - progress(t, panel.at, PANEL_MS);
  // What the entry covers goes away entirely, so that it reads on a calm background.
  const stepBack = (i: number | null, box: Rect) =>
    panel.index === null || i === panel.index
      ? 1
      : 1 - (overlaps(box, panel.place) ? 1 : PANEL_DIM) * panelIn;

  // Profiles: out of the doorway, carrying its light, into their own colour.
  const rects: Rect[] = [];
  const steps: number[] = [];
  const crossFade = progress(t, s.tilesAt, REDUCED_FADE_MS);
  for (let i = 0; i < rt.count; i++) {
    const tile = el.tiles[i];
    const home = L.tiles[i];
    if (!tile || !home) continue;
    const { rect, p, departed } = tileAt(L, s, i, t);
    const focus = focusAmount(s, i, t);
    let r = scaleRect(rect, 1 + (L.focusScale - 1) * focus);
    let radius = L.tileRadius;
    if (opening === i) {
      r = lerpRect(r, screen, grow);
      radius = lerp(radius, 0, grow);
    }
    rects.push(r);
    setRect(tile, r);
    tile.style.borderRadius = `${radius}px`;
    const shown = reduced ? crossFade : departed ? 1 : 0;
    const step = stepBack(i, home);
    steps[i] = step;
    tile.style.opacity = String(
      shown * step * (opening !== null && opening !== i ? 1 - othersOut : 1),
    );
    const lift = focus * (1 - grow);
    tile.style.boxShadow =
      lift > 0.01
        ? `0 ${18 * u}px ${40 * u}px ${-14 * u}px rgb(0 0 0 / ${(0.85 * lift).toFixed(3)})`
        : "none";
    tile.style.zIndex = opening === i ? "5" : i === s.focus ? "3" : "2";
    const [light, initial, tileShade] = Array.from(tile.children) as HTMLElement[];
    if (light) {
      placeDoorway(light, r, L.orientation);
      light.style.opacity = String(reduced ? 0 : 1 - clamp01((p - 0.3) / 0.55));
    }
    if (initial) {
      const settledP = reduced ? 1 : p;
      const leaving = opening === i ? 1 - progress(t, s.openAt + OPEN.delay, 220, ease.exit) : 1;
      initial.style.opacity = String(clamp01((settledP - 0.55) / 0.45) * leaving);
      const ratio = r.h / home.h;
      initial.style.fontSize = `${L.initialSize * (ratio > 1.5 ? 1 : ratio)}px`;
    }
    if (tileShade) tileShade.style.opacity = String(opening === i ? shade : 0);
  }

  // Names, heading, status and actions.
  const anchor = contentAt(rt);
  for (let i = 0; i < rt.count; i++) {
    const name = el.names[i];
    if (!name) continue;
    const np = reduced
      ? crossFade
      : progress(t, s.tilesAt - R.tiles + R.names + i * R.nameStagger, R.nameDur, ease.enter);
    const at = L.names[i] ?? { x: 0, y: 0 };
    const nameBox = { x: at.x, y: at.y, w: (L.tiles[i]?.w ?? 0) * 1.2, h: name.offsetHeight };
    // A name goes with its profile.
    const step = Math.min(steps[i] ?? 1, stepBack(i, nameBox));
    name.style.opacity = String(np * step * (1 - othersOut));
    name.style.transform = reduced ? "" : `translateY(${8 * u * (1 - np)}px)`;
    const focused = focusAmount(s, i, t) > 0.5;
    if (name.dataset.focused !== String(focused)) name.dataset.focused = String(focused);
  }
  const fadeIn = (at: number, duration: number) =>
    reduced
      ? progress(t, Math.min(anchor, at), REDUCED_FADE_MS)
      : progress(t, at, duration, ease.enter);
  const hp = fadeIn(anchor - R.tiles + R.heading, R.headingDur);
  if (el.headingBlock) {
    el.headingBlock.style.opacity = String(hp * (1 - othersOut));
    el.headingBlock.style.transform = reduced ? "" : `translateY(${16 * u * (1 - hp)}px)`;
  }
  if (el.status) el.status.style.opacity = String(progress(t, rt.statusAt, REDUCED_FADE_MS));
  if (el.actions) {
    const ap = fadeIn(anchor - R.tiles + R.actions, R.actionsDur);
    const actionsBox = {
      x: L.left,
      y: L.actionsTop,
      w: el.actions.offsetWidth,
      h: el.actions.offsetHeight,
    };
    el.actions.style.opacity = String(ap * stepBack(null, actionsBox) * (1 - othersOut));
  }
  if (el.panel) {
    const pp = panel.open ? progress(t, panel.at, PANEL_MS, ease.enter) : 0;
    const shift = (1 - pp) * 8 * u * (panel.side === "left" ? 1 : -1);
    el.panel.style.opacity = String(pp * (1 - othersOut));
    el.panel.style.transform = reduced || panel.side === "below" ? "" : `translateX(${shift}px)`;
  }

  // The doorway that opens by itself (one profile).
  if (el.door) {
    if (opening === "door") {
      const d = lerpRect(doorAt(L, s, t), screen, grow);
      setRect(el.door, d);
      placeDoorway(el.door, d, L.orientation);
      el.door.style.visibility = "visible";
      const doorShade = el.door.firstElementChild as HTMLElement | null;
      if (doorShade) doorShade.style.opacity = String(shade);
    } else {
      el.door.style.visibility = "hidden";
    }
  }

  // The frame: the logo's corners, then the doorway, then the current profile.
  let frame: Rect;
  let arm: number;
  let stroke: number;
  let frameOpacity = 1;
  const lockAt = s.t0 + R.lock;
  const flyTo = inflate(doorAt(L, s, lockAt), L.flyPad);
  const focused = rects[s.focus];
  if (rt.intro && t < s.t0 + R.fly) {
    frame = L.mark;
    arm = L.markArm;
    stroke = L.markStroke;
    frameOpacity = lockIn;
  } else if (rt.intro && t < lockAt && !reduced) {
    const p = progress(t, s.t0 + R.fly, R.flyDur, ease.travel);
    frame = lerpRect(L.mark, flyTo, p);
    arm = lerp(L.markArm, L.doorArm, p);
    stroke = lerp(L.markStroke, L.stroke, p);
  } else if (t < s.tilesAt || !focused) {
    const p = rt.intro && !reduced ? progress(t, lockAt, R.lockDur) : 1;
    frame = lerpRect(flyTo, inflate(doorAt(L, s, t), L.doorPad), p);
    arm = L.doorArm;
    stroke = L.stroke;
    // With reduced motion the frame does not wait on the doorway.
    if (reduced) frameOpacity = 0;
  } else {
    const pp = reduced ? 1 : progress(t, s.tilesAt, R.tileDur, ease.enter);
    const pad = lerp(L.doorPad, L.tilePad, pp);
    const glide = progress(t, s.focusAt, FOCUS_MS);
    const from = rects[s.previousFocus] ?? focused;
    frame =
      s.focus === s.previousFocus
        ? inflate(focused, pad)
        : lerpRect(inflate(from, pad), inflate(focused, pad), glide);
    arm = lerp(L.doorArm, L.tileArm, pp);
    stroke = L.stroke;
    if (reduced) frameOpacity = crossFade;
  }
  if (opening !== null) {
    const from = opening === "door" ? inflate(doorAt(L, s, t), L.doorPad) : frame;
    frame = lerpRect(from, inflate(screen, -OPEN_INSET * u), grow);
    frameOpacity = 1 - progress(t, s.openAt + OPEN.delay, OPEN.frameOut, ease.exit);
  }
  if (el.framePath) {
    el.framePath.setAttribute("d", cornersPath(frame, arm));
    el.framePath.style.strokeWidth = `${stroke}px`;
  }
  if (el.frame) el.frame.style.opacity = String(frameOpacity);
}

/**
 * The profile picker as a scene: the hall from the intro, the logo's frame corners that fly
 * onto its lit doorway, and the profiles that come out of it (docs/design/DESIGN_SYSTEM.md,
 * section 10). The corners stay as the current profile's frame; choosing a profile opens its
 * door to the full screen. Everything moves from one `paint(t)` per animation frame.
 */
export function ProfileHall({
  profiles,
  initialFocus,
  intro,
  heading,
  context,
  alert,
  status,
  actions,
  onChoose,
  opening,
  onOpened,
  panel,
  onPanelCancel,
}: ProfileHallProps) {
  const { t } = useTranslation();
  const reduced = useMediaQuery("(prefers-reduced-motion: reduce)");
  const [withIntro] = useState(intro);
  const [videoOrientation] = useState<Orientation>(() =>
    window.innerHeight > window.innerWidth ? "portrait" : "landscape",
  );
  const viewport = useViewport();
  const count = profiles?.length ?? 0;
  const [measured, setMeasured] = useState<Measured>({
    heading: 0,
    actions: 0,
    lockup: 0,
    name: 0,
    status: 0,
  });
  const [fontsLoaded, setFontsLoaded] = useState(0);
  const layout = useMemo(
    () => layoutHall(viewport.width, viewport.height, count, measured),
    [viewport.width, viewport.height, count, measured],
  );
  const [introPlaying, setIntroPlaying] = useState(withIntro);
  const [ready, setReady] = useState(false);
  const headingId = "profile-hall-heading";

  const rt = useRef<Runtime>({
    el: {
      root: null,
      hall: null,
      still: null,
      video: null,
      dim: null,
      scrim: null,
      main: null,
      lockup: null,
      skip: null,
      headingBlock: null,
      status: null,
      actions: null,
      frame: null,
      framePath: null,
      door: null,
      panel: null,
      tiles: [],
      names: [],
    },
    layout: null,
    scene: {
      t0: T.t0,
      tilesAt: Infinity,
      settled: !intro,
      reduced: false,
      focus: 0,
      previousFocus: 0,
      focusAt: -Infinity,
      opening: null,
      openAt: Infinity,
    },
    intro,
    count: 0,
    clock: null,
    statusAt: Infinity,
    scrollTop: 0,
    skipped: false,
    videoHidden: false,
    opened: false,
    stopSound: undefined,
    onOpened,
    onPanelCancel,
    panel: { index: null, open: false, at: -Infinity, place: { x: 0, y: 0, w: 0, h: 0 }, side: "" },
  });
  const frameRequest = useRef(0);
  const introPlayingRef = useRef(withIntro);
  const readyRef = useRef(false);

  // Side effects of time passing: the intro ends, the profiles become usable, a door opened.
  const tick = (t: number) => {
    const r = rt.current;
    if (introPlayingRef.current && t >= r.scene.t0 + R.wordOutDur) {
      introPlayingRef.current = false;
      setIntroPlaying(false);
    }
    if (!readyRef.current && t >= contentAt(r) && !(r.intro && t < r.scene.t0)) {
      readyRef.current = true;
      setReady(true);
    }
    if (r.scene.opening !== null && !r.opened && t >= r.scene.openAt + OPEN.delay + OPEN.grow) {
      r.opened = true;
      revealApp();
      r.onOpened();
    }
  };
  const tickRef = useRef(tick);
  useLayoutEffect(() => {
    tickRef.current = tick;
  });

  const run = () => {
    if (frameRequest.current) return;
    const step = () => {
      frameRequest.current = 0;
      const r = rt.current;
      const t = time(r);
      paint(r, t);
      tickRef.current(t);
      const moving =
        r.clock === null || t <= busyUntil(r) || (r.scene.opening !== null && !r.opened);
      // Lets tests (and anything else) wait for the hall to come to rest.
      r.el.root?.setAttribute("data-motion", moving ? "running" : "idle");
      if (moving && r.clock !== null) frameRequest.current = requestAnimationFrame(step);
    };
    frameRequest.current = requestAnimationFrame(step);
  };
  const runRef = useRef(run);
  useLayoutEffect(() => {
    runRef.current = run;
  });

  const startClock = () => {
    const r = rt.current;
    if (r.clock !== null) return;
    r.clock = performance.now();
    if (!r.skipped) r.stopSound = playStartSound();
    runRef.current();
  };

  const skip = () => {
    const r = rt.current;
    const t = time(r);
    if (!r.intro || r.skipped || t >= r.scene.t0) return;
    r.skipped = true;
    r.videoHidden = true;
    r.stopSound?.();
    r.clock = performance.now() - r.scene.t0;
    runRef.current();
  };

  const moveFocus = (index: number) => {
    const r = rt.current;
    const s = r.scene;
    const t = time(r);
    if (s.opening !== null || index === s.focus || t < s.tilesAt) return;
    s.previousFocus = s.focus;
    s.focus = index;
    s.focusAt = t;
    runRef.current();
  };

  // Mount: start the clock. Without the intro the hall starts settled, at the moment the
  // profiles would leave the doorway; with reduced motion the intro shows its still image.
  useLayoutEffect(() => {
    const r = rt.current;
    r.scene.reduced = reduced;
    if (!r.intro) r.clock = performance.now() - (T.t0 + R.tiles);
    else if (reduced) startClock();
    runRef.current();
    const timer = r.intro
      ? window.setTimeout(() => {
          if (rt.current.clock !== null) return;
          rt.current.videoHidden = true;
          startClock();
        }, START_TIMEOUT_MS)
      : undefined;
    return () => {
      window.clearTimeout(timer);
      cancelAnimationFrame(frameRequest.current);
      frameRequest.current = 0;
    };
    // Mount only: whether the intro plays, and how, is decided once.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // After every render: hand the latest props to the animation and draw at once, so that
  // nothing shows in a stale state.
  useLayoutEffect(() => {
    const r = rt.current;
    const s = r.scene;
    r.layout = layout;
    r.count = count;
    r.onOpened = onOpened;
    r.onPanelCancel = onPanelCancel;
    if (s.reduced !== reduced) s.reduced = reduced;
    const t = time(r);
    const panelIndex = panel && panel.index < count ? panel.index : null;
    if (panelIndex !== null && (!r.panel.open || r.panel.index !== panelIndex)) {
      r.panel = { ...r.panel, index: panelIndex, open: true, at: t };
      if (panelIndex !== s.focus) {
        s.previousFocus = s.focus;
        s.focus = panelIndex;
        s.focusAt = t;
      }
    } else if (panelIndex === null && r.panel.open) {
      r.panel = { ...r.panel, open: false, at: t };
    }
    if (panelIndex !== null) {
      const { side, ...place } = panelPlace(layout, panelIndex);
      r.panel.side = side;
      r.panel.place = { ...place, h: r.el.panel?.offsetHeight ?? place.h };
    }
    if (profiles && s.tilesAt === Infinity) {
      s.tilesAt = Math.max(earliest(r), t);
      const first = Math.min(Math.max(0, initialFocus), Math.max(0, count - 1));
      s.focus = first;
      s.previousFocus = first;
    }
    if (s.focus >= count && count > 0) {
      s.focus = count - 1;
      s.previousFocus = count - 1;
    }
    if (!profiles && status && r.statusAt === Infinity) {
      r.statusAt = Math.max(earliest(r), t + (status.delay ? LOADING_GRACE_MS : 0));
    }
    if (opening !== null && s.opening === null && !r.opened) {
      const animate =
        !s.reduced && (opening === "door" ? r.intro : opening < count && t >= s.tilesAt);
      if (animate) {
        if (typeof opening === "number" && opening !== s.focus) {
          s.previousFocus = s.focus;
          s.focus = opening;
          s.focusAt = t;
        }
        s.opening = opening;
        s.openAt = opening === "door" ? Math.max(t, s.t0 + R.lock + R.lockDur) : t;
        r.scrollTop = r.el.main?.scrollTop ?? 0;
      } else {
        r.opened = true;
        r.onOpened();
      }
    }
    paint(r, t);
    runRef.current();
  });

  // Measure what the layout depends on (after fonts load too).
  useLayoutEffect(() => {
    const el = rt.current.el;
    const next: Measured = {
      heading: el.headingBlock?.offsetHeight ?? 0,
      actions: el.actions?.offsetHeight ?? 0,
      lockup: el.lockup?.offsetHeight ?? 0,
      name: Math.max(0, ...el.names.slice(0, count).map((name) => name?.offsetHeight ?? 0)),
      status: el.status?.offsetHeight ?? 0,
    };
    setMeasured((previous) =>
      (Object.keys(next) as (keyof Measured)[]).every((key) => previous[key] === next[key])
        ? previous
        : next,
    );
  }, [count, layout, heading, context, alert, status, fontsLoaded]);
  useEffect(() => {
    // Not every engine (or test DOM) has the Font Loading API.
    if (!("fonts" in document)) return;
    void document.fonts.ready.then(() => {
      setFontsLoaded((n) => n + 1);
    });
  }, []);

  // The profiles become usable: the current one takes focus unless something else has it.
  useEffect(() => {
    if (!ready || introPlaying) return;
    const active = document.activeElement;
    if (active && active !== document.body) return;
    rt.current.el.tiles[rt.current.scene.focus]?.focus({ preventScroll: true });
  }, [ready, introPlaying]);

  // During the intro any key, click or tap skips it. Afterwards the arrow keys move the
  // frame between the profiles, in rows and columns.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const r = rt.current;
      if (r.intro && !r.skipped && time(r) < r.scene.t0) {
        skip();
        if (!event.ctrlKey && !event.metaKey && !event.altKey) event.preventDefault();
        return;
      }
      if (r.panel.open) {
        if (event.key === "Escape" && r.scene.opening === null) {
          event.preventDefault();
          r.onPanelCancel?.();
        }
        return;
      }
      const tiles = r.el.tiles.slice(0, r.count);
      const current = tiles.findIndex((tile) => tile === document.activeElement);
      if (current < 0 || r.scene.opening !== null || !r.layout) return;
      const columns = r.layout.columns;
      const moves: Record<string, number> = {
        ArrowLeft: current - 1,
        ArrowRight: current + 1,
        ArrowUp: current - columns,
        ArrowDown: current + columns,
      };
      const target = moves[event.key];
      if (target === undefined) return;
      event.preventDefault();
      if (target < 0 || target >= r.count) return;
      moveFocus(target);
      tiles[target]?.focus();
    };
    const onPointerDown = () => {
      const r = rt.current;
      if (r.intro && time(r) < r.scene.t0) skip();
    };
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, []);

  // While the intro plays, its skip button has focus (everything else is inert).
  useEffect(() => {
    if (introPlaying) rt.current.el.skip?.querySelector("button")?.focus();
  }, [introPlaying]);

  // When a PIN entry closes, focus goes back to its profile.
  const lastPanel = useRef<number | null>(null);
  useEffect(() => {
    const was = lastPanel.current;
    lastPanel.current = panel?.index ?? null;
    if (panel || was === null) return;
    const active = document.activeElement;
    if (active && active !== document.body) return;
    rt.current.el.tiles[was]?.focus({ preventScroll: true });
  }, [panel]);

  const panelSpot = panel && panel.index < count ? panelPlace(layout, panel.index) : null;
  const media = introMedia[layout.orientation];
  const video = introMedia[videoOrientation];
  const lockupTop = layout.lockup.centreY - measured.lockup / 2;
  const contentWidth = Math.max(0, layout.width - 2 * layout.left);

  return (
    <div
      ref={(node) => {
        rt.current.el.root = node;
      }}
      className="fixed inset-0 isolate overflow-hidden bg-canvas text-fg"
      data-fonts={fontsLoaded}
    >
      {/* The hall: decorative. */}
      <div
        ref={(node) => {
          rt.current.el.hall = node;
        }}
        aria-hidden="true"
        className="absolute"
        style={{
          left: layout.cover.x,
          top: layout.cover.y,
          width: layout.cover.w,
          height: layout.cover.h,
          transformOrigin: `${layout.doorInImage.x + layout.doorInImage.w / 2}px ${layout.doorInImage.y + layout.doorInImage.h / 2}px`,
        }}
      >
        <img
          ref={(node) => {
            rt.current.el.still = node;
          }}
          src={media.still}
          alt=""
          className="absolute inset-0 size-full"
        />
        {withIntro && introPlaying && !reduced && (
          <video
            ref={(node) => {
              rt.current.el.video = node;
            }}
            autoPlay
            muted
            playsInline
            preload="auto"
            disablePictureInPicture
            className="absolute inset-0 size-full object-cover"
            onPlaying={startClock}
            onEnded={() => {
              rt.current.videoHidden = true;
              paint(rt.current, time(rt.current));
            }}
          >
            <source src={video.webm} type="video/webm" />
            <source
              src={video.mp4}
              type="video/mp4"
              onError={() => {
                rt.current.videoHidden = true;
                startClock();
              }}
            />
          </video>
        )}
        <div
          ref={(node) => {
            rt.current.el.dim = node;
          }}
          className="absolute bg-[#141217]"
          style={{
            left: layout.doorInImage.x,
            top: layout.doorInImage.y,
            width: layout.doorInImage.w,
            height: layout.doorInImage.h,
          }}
        />
      </div>
      <div
        ref={(node) => {
          rt.current.el.scrim = node;
        }}
        aria-hidden="true"
        className="absolute inset-0 bg-canvas"
      />

      <main
        id="main"
        ref={(node) => {
          rt.current.el.main = node;
        }}
        className={cx(
          "absolute inset-0 overflow-x-hidden",
          introPlaying ? "overflow-y-hidden" : "overflow-y-auto",
        )}
      >
        <div
          inert={!ready || opening !== null}
          className="relative"
          style={{ height: layout.contentHeight }}
        >
          {withIntro && (
            <div
              ref={(node) => {
                rt.current.el.lockup = node;
              }}
              aria-hidden="true"
              className="pointer-events-none absolute grid grid-cols-[auto_auto] items-center"
              style={{ left: layout.lockup.left, top: lockupTop, fontSize: layout.lockup.word }}
            >
              <svg
                viewBox="0 0 64 64"
                fill="none"
                className="block"
                style={{
                  width: layout.lockup.mark,
                  height: layout.lockup.mark,
                  marginRight: layout.lockup.gap,
                }}
              >
                <path
                  d="M26 22h14M26 32h10M26 22v20"
                  stroke="currentColor"
                  strokeWidth="4"
                  strokeLinecap="round"
                />
              </svg>
              <span className="-mr-[0.32em] leading-none font-semibold tracking-[0.32em] [font-stretch:125%]">
                FRAMEHALL
              </span>
              <span
                className="col-start-2 leading-[1.3] font-[450] text-fg-muted"
                style={{ fontSize: layout.lockup.tag, marginTop: layout.lockup.tagGap }}
              >
                {t("profiles.tagline")}
              </span>
            </div>
          )}

          <div
            ref={(node) => {
              rt.current.el.headingBlock = node;
            }}
            className="absolute z-1 flex flex-col"
            style={{ left: layout.left, top: layout.headingTop, width: contentWidth }}
          >
            <h1
              id={headingId}
              className="font-display leading-none font-[650] tracking-[-0.02em]"
              style={{ fontSize: layout.headingSize }}
            >
              {heading}
            </h1>
            {context && <p className="mt-3 text-body text-fg-muted">{context}</p>}
            {alert && <div className="mt-5 max-w-md">{alert}</div>}
          </div>

          {status && !profiles && (
            <div
              ref={(node) => {
                rt.current.el.status = node;
              }}
              className="absolute z-1"
              style={{
                left: layout.left,
                top: layout.gridTop,
                width: Math.min(contentWidth, 512),
              }}
            >
              {status.content}
            </div>
          )}

          {profiles && (
            <ul aria-labelledby={headingId}>
              {profiles.map((profile, index) => (
                <li key={profile.id} inert={panel != null && panel.index !== index}>
                  <AriaButton
                    ref={(node) => {
                      rt.current.el.tiles[index] = node;
                    }}
                    aria-label={profile.label}
                    onPress={() => {
                      onChoose(index);
                    }}
                    onFocus={() => {
                      moveFocus(index);
                    }}
                    onHoverStart={() => {
                      // Never pull focus out of a PIN entry.
                      if (rt.current.panel.open) return;
                      moveFocus(index);
                      rt.current.el.tiles[index]?.focus({ preventScroll: true });
                    }}
                    className={cx(
                      "absolute cursor-default overflow-hidden p-0 outline-none select-none",
                      avatarTone(profile.name),
                    )}
                  >
                    <span
                      aria-hidden="true"
                      className="absolute inset-0 bg-no-repeat"
                      style={{ backgroundImage: `url("${media.still}")` }}
                    />
                    {profile.picture ? (
                      <img
                        src={profile.picture}
                        alt=""
                        draggable={false}
                        className="absolute inset-0 size-full object-cover"
                      />
                    ) : (
                      <span
                        aria-hidden="true"
                        className="absolute inset-0 flex items-center justify-center font-display leading-none font-semibold text-fg"
                      >
                        {initialOf(profile.name)}
                      </span>
                    )}
                    <span aria-hidden="true" className="absolute inset-0 bg-canvas opacity-0" />
                  </AriaButton>
                </li>
              ))}
            </ul>
          )}

          {profiles?.map((profile, index) => {
            const at = layout.names[index] ?? { x: 0, y: 0 };
            const width = layout.tiles[index]?.w ?? 0;
            return (
              <div
                key={profile.id}
                ref={(node) => {
                  rt.current.el.names[index] = node;
                }}
                aria-hidden="true"
                data-focused="false"
                className="group pointer-events-none absolute z-1 flex flex-col gap-1"
                style={{ left: at.x, top: at.y, width: width * 1.2, fontSize: layout.nameSize }}
              >
                <span className="flex min-w-0 items-center gap-[0.4em] leading-[1.2] font-[550] text-fg-muted group-data-[focused=true]:text-fg">
                  <span className="truncate">{profile.name}</span>
                  {profile.pin && <Lock className="size-[0.78em] shrink-0 text-fg-subtle" />}
                </span>
                {profile.note && (
                  <span
                    className={cx(
                      "text-caption",
                      profile.note.tone === "warning" ? "text-warning" : "text-accent",
                    )}
                  >
                    {profile.note.text}
                  </span>
                )}
              </div>
            );
          })}

          <div
            ref={(node) => {
              rt.current.el.actions = node;
            }}
            inert={panel != null}
            className="absolute z-1 flex flex-wrap gap-3"
            style={{ left: layout.left, top: layout.actionsTop, maxWidth: contentWidth }}
          >
            {actions}
          </div>

          {panel && panelSpot && (
            <div
              ref={(node) => {
                rt.current.el.panel = node;
              }}
              className="absolute z-6"
              style={{ left: panelSpot.x, top: panelSpot.y, width: panelSpot.w }}
            >
              {panel.content}
            </div>
          )}

          <span
            ref={(node) => {
              rt.current.el.door = node;
            }}
            aria-hidden="true"
            className="invisible absolute z-5 bg-no-repeat"
            style={{ backgroundImage: `url("${media.still}")` }}
          >
            <span className="absolute inset-0 bg-canvas opacity-0" />
          </span>

          <svg
            ref={(node) => {
              rt.current.el.frame = node;
            }}
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 z-8 overflow-visible"
            width={layout.width}
            height={layout.contentHeight}
            fill="none"
          >
            <path
              ref={(node) => {
                rt.current.el.framePath = node;
              }}
              className="stroke-accent"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </div>

        {introPlaying && (
          <div
            ref={(node) => {
              rt.current.el.skip = node;
            }}
            className="fixed right-0 bottom-0 z-10 p-6 sm:p-10"
          >
            <Button variant="secondary" size="sm" onPress={skip}>
              {t("intro.skip")}
            </Button>
          </div>
        )}
      </main>
    </div>
  );
}
