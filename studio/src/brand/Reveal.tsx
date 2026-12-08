import { useEffect, useRef } from "react";

import { endReveal, useRevealing } from "./start";

/** Matches the spec's 480 ms fade after a profile's door opened. */
const REVEAL_MS = 480;

/**
 * After a profile's door opened to the full screen, Studio fades in from the canvas.
 * Decorative and click-through: the page under it is usable at once.
 */
export function Reveal() {
  const revealing = useRevealing();
  return revealing ? <RevealLayer /> : null;
}

function RevealLayer() {
  const layer = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = layer.current;
    if (!element || typeof element.animate !== "function") {
      endReveal();
      return;
    }
    const animation = element.animate([{ opacity: 1 }, { opacity: 0 }], {
      duration: REVEAL_MS,
      easing: "cubic-bezier(0.2, 0, 0, 1)",
      fill: "forwards",
    });
    animation.onfinish = endReveal;
    return () => {
      animation.cancel();
    };
  }, []);
  return (
    <div
      ref={layer}
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-(--z-intro) bg-canvas"
    />
  );
}
