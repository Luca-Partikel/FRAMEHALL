import { Spinner } from "../design-system/Spinner";
import { Wordmark } from "../design-system/Wordmark";

/** Shown while the first route's code loads. */
export function StartupScreen() {
  return (
    <div className="grid min-h-dvh place-items-center bg-canvas">
      <div className="flex flex-col items-center gap-6 text-fg-muted">
        <Wordmark />
        <Spinner label="Loading FRAMEHALL Studio" />
      </div>
    </div>
  );
}
