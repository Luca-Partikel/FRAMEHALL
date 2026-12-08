import { ProgressBar as AriaProgressBar } from "react-aria-components";

import { cx } from "./cx";

export interface ProgressBarProps {
  /** What is progressing, as its accessible name ("Heat (1995)"). */
  label: string;
  /** Done so far, from 0 to `maxValue`. */
  value: number;
  maxValue: number;
  /** The text read and shown for the value, such as "1.2 GB of 4.0 GB". */
  valueText: string;
  className?: string;
}

/**
 * Determinate progress of a longer task (downloads). When the total is unknown, show a
 * `Spinner` with the amount done instead: a bar that cannot fill says nothing.
 */
export function ProgressBar({ label, value, maxValue, valueText, className }: ProgressBarProps) {
  const total = Math.max(maxValue, 1);
  const done = Math.min(Math.max(value, 0), total);
  return (
    <AriaProgressBar
      aria-label={label}
      value={done}
      maxValue={total}
      valueLabel={valueText}
      className={cx("flex flex-col gap-1.5", className)}
    >
      <div className="h-1.5 overflow-hidden rounded-full bg-fill">
        <div
          className="h-full rounded-full bg-accent-solid transition-[width] duration-(--duration-base) ease-standard"
          style={{ width: `${String(Math.round((done / total) * 1000) / 10)}%` }}
        />
      </div>
      <span className="text-caption text-fg-muted tabular-nums">{valueText}</span>
    </AriaProgressBar>
  );
}
