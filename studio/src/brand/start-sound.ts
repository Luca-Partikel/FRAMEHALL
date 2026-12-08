import { startSound } from "./assets";
import { isStartPreferenceOn } from "./preferences";

// Sound that starts later than this after the intro would no longer belong to it.
const LATEST_START_MS = 1000;
const FADE_OUT_S = 0.25;

let context: AudioContext | undefined;
let decoded: Promise<AudioBuffer | undefined> | undefined;

/**
 * Browsers let a page play sound only after a user gesture. Call this inside one (the
 * sign-in submit), so that the start sound can play once Core has answered. Also starts
 * loading the sound.
 */
export function unlockStartSound(): void {
  if (!isStartPreferenceOn("sound") || typeof AudioContext === "undefined") return;
  try {
    context ??= new AudioContext();
  } catch {
    return;
  }
  const audio = context;
  audio.resume().catch(() => undefined);
  decoded ??= fetch(startSound)
    .then((response) => {
      if (!response.ok) throw new Error(`start sound: HTTP ${String(response.status)}`);
      return response.arrayBuffer();
    })
    .then((data) => audio.decodeAudioData(data))
    .catch(() => {
      // Try again on the next sign-in.
      decoded = undefined;
      return undefined;
    });
}

/**
 * Plays the start sound if it is on and was unlocked. Returns a function that fades it out
 * (for a skipped intro).
 */
export function playStartSound(): () => void {
  const audio = context;
  const sound = decoded;
  if (!audio || !sound || !isStartPreferenceOn("sound")) return () => undefined;

  const requested = performance.now();
  const gain = audio.createGain();
  gain.connect(audio.destination);
  let source: AudioBufferSourceNode | undefined;
  let stopped = false;

  void sound.then(async (buffer) => {
    if (!buffer) return;
    await audio.resume().catch(() => undefined);
    if (stopped || audio.state !== "running") return;
    if (performance.now() - requested > LATEST_START_MS) return;
    source = audio.createBufferSource();
    source.buffer = buffer;
    source.connect(gain);
    source.start();
  });

  return () => {
    stopped = true;
    if (!source) return;
    const now = audio.currentTime;
    gain.gain.setValueAtTime(gain.gain.value, now);
    gain.gain.linearRampToValueAtTime(0, now + FADE_OUT_S);
    try {
      source.stop(now + FADE_OUT_S);
    } catch {
      // Already stopped.
    }
  };
}
