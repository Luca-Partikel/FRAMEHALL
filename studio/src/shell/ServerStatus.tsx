import { useTranslation } from "react-i18next";

import { cx } from "../design-system/cx";
import { Skeleton } from "../design-system/Skeleton";
import { useServerSummary, type ServerState } from "./server-state";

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

/** The dot repeats the state in colour; the text next to it (or for assistive technology) says it. */
function StatusDot({ state, className }: { state: ServerState; className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cx("size-2 shrink-0 rounded-full", dotTones[state], className)}
    />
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
  const { t } = useTranslation();
  const { state, name } = useServerSummary();
  const label = t(`server.state.${state}`);

  if (compact) {
    return (
      <div className="grid place-items-center py-4">
        <StatusDot state={state} />
        <span role="status" className="sr-only">
          {t("server.status", { name: name ?? "", state: label })}
        </span>
      </div>
    );
  }

  return (
    <div className="flex items-start gap-3 px-3 py-2">
      <StatusDot state={state} className="mt-1.5" />
      <div className="min-w-0">
        {name === undefined && state !== "unreachable" ? (
          <Skeleton shape="text" className="w-28 text-body-sm" />
        ) : (
          <p className="truncate text-body-sm font-medium text-fg">
            {name ?? t("server.notConnected")}
          </p>
        )}
        <p role="status" className={cx("text-caption", labelTones[state])}>
          {label}
        </p>
      </div>
    </div>
  );
}
