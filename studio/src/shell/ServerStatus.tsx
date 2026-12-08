import { cx } from "../design-system/cx";
import { Skeleton } from "../design-system/Skeleton";
import { serverStateLabels, useServerSummary, type ServerState } from "./server-state";

const dotTones: Record<ServerState, string> = {
  checking: "bg-fg-subtle",
  online: "bg-success",
  degraded: "bg-warning",
  unreachable: "bg-danger",
};

const labelTones: Record<ServerState, string> = {
  checking: "text-fg-muted",
  online: "text-success",
  degraded: "text-warning",
  unreachable: "text-danger",
};

function StatusDot({ state }: { state: ServerState }) {
  return (
    <span aria-hidden="true" className="relative flex size-2.5 shrink-0">
      {state === "online" && (
        <span className="absolute inset-0 rounded-full bg-success opacity-40 motion-safe:animate-pulse-ring" />
      )}
      <span className={cx("relative size-2.5 rounded-full", dotTones[state])} />
    </span>
  );
}

export interface ServerStatusProps {
  /** Icon-rail variant: only the dot, with the full status as text for assistive technology. */
  compact?: boolean;
}

/**
 * The connected server's name and readiness, from Core's public endpoints. Changes in
 * state are announced politely.
 */
export function ServerStatus({ compact = false }: ServerStatusProps) {
  const { state, name } = useServerSummary();
  const label = serverStateLabels[state];

  if (compact) {
    return (
      <div className="grid place-items-center py-4">
        <StatusDot state={state} />
        <span role="status" className="sr-only">
          Server {name ?? ""}: {label}
        </span>
      </div>
    );
  }

  return (
    <div className="rounded-lg bg-fill px-3 py-3 ring-1 ring-line ring-inset">
      <p className="eyebrow text-fg-subtle">Server</p>
      {name === undefined && state !== "unreachable" ? (
        <Skeleton shape="text" className="mt-2 w-28" />
      ) : (
        <p className="mt-1 truncate text-body font-medium text-fg">{name ?? "Not connected"}</p>
      )}
      <p
        role="status"
        className={cx("mt-1 flex items-center gap-2 text-body-sm", labelTones[state])}
      >
        <StatusDot state={state} />
        {label}
      </p>
    </div>
  );
}
