import { CircleCheck, CircleX, Server } from "lucide-react";

import { describeError } from "../api/problem";
import { useReadiness, useSystemInfo } from "../api/system";
import { useStickyError } from "../api/use-sticky-error";
import { Badge, type BadgeTone } from "../design-system/Badge";
import { cx } from "../design-system/cx";
import { LoadingRegion, Skeleton } from "../design-system/Skeleton";
import { ErrorState } from "../design-system/StatePanel";
import { checkLabel } from "../shell/server-state";

const readinessBadge: Record<"ready" | "not_ready", { tone: BadgeTone; label: string }> = {
  ready: { tone: "success", label: "Ready" },
  not_ready: { tone: "warning", label: "Needs attention" },
};

/** The connected server's identity and readiness, from Core's public endpoints. */
export function ServerOverview() {
  const info = useSystemInfo();
  const readiness = useReadiness();

  // Errors stay on screen during re-checks instead of flashing back to loading.
  const infoError = useStickyError(info);
  const readinessError = useStickyError(readiness);
  const failure = infoError ?? readinessError;
  const serverInfo = info.data;
  const status = readiness.data;
  if (failure && (!serverInfo || !status)) {
    const message = describeError(failure);
    return (
      <ErrorState
        title={message.title}
        description={message.description}
        code={message.code}
        headingLevel={3}
        retrying={info.isFetching || readiness.isFetching}
        onRetry={() => {
          void info.refetch();
          void readiness.refetch();
        }}
      />
    );
  }

  if (!serverInfo || !status) {
    return (
      <LoadingRegion label="Loading server status" className="flex flex-col gap-4">
        <Skeleton shape="text" className="w-40 text-title-2" />
        <Skeleton shape="text" className="w-64" />
        <div className="mt-2 grid gap-3 sm:grid-cols-3">
          <Skeleton className="h-16" />
          <Skeleton className="h-16" />
          <Skeleton className="h-16" />
        </div>
      </LoadingRegion>
    );
  }

  // A failed re-check keeps the last answer on screen, marked as out of date.
  const stale = failure ? describeError(failure) : undefined;
  const badge = stale
    ? { tone: "danger" as const, label: "Unreachable" }
    : readinessBadge[status.status];
  const checks = Object.entries(status.checks);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex items-center gap-4">
          <div className="grid size-11 place-items-center rounded-lg bg-fill text-fg-muted">
            <Server aria-hidden="true" className="size-5" />
          </div>
          <div>
            <h3 className="text-title-2 font-semibold text-fg">{serverInfo.server_name}</h3>
            <p className="text-body-sm text-fg-muted">
              {serverInfo.product} Core {serverInfo.version} · API {serverInfo.api_version}
            </p>
          </div>
        </div>
        <Badge tone={badge.tone}>{badge.label}</Badge>
      </div>
      {stale && (
        <p role="alert" className="rounded-md bg-danger-subtle px-4 py-3 text-body-sm text-danger">
          {stale.title}. The details below are from the last successful check.
        </p>
      )}
      <ul aria-label="Readiness checks" className="grid gap-3 sm:grid-cols-3">
        {checks.map(([name, check]) => {
          const ok = check.status === "ok";
          const Icon = ok ? CircleCheck : CircleX;
          return (
            <li
              key={name}
              className={cx(
                "flex items-start gap-3 rounded-lg px-4 py-3 ring-1 ring-inset",
                ok ? "bg-fill ring-line" : "bg-danger-subtle ring-danger/30",
              )}
            >
              <Icon
                aria-hidden="true"
                className={cx("mt-0.5 size-4 shrink-0", ok ? "text-success" : "text-danger")}
              />
              <div className="min-w-0">
                <p className="text-body-sm font-medium text-fg">{checkLabel(name)}</p>
                <p className="text-caption text-fg-muted">
                  {ok ? "Working" : `Not working${check.detail ? ` (${check.detail})` : ""}`}
                </p>
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
