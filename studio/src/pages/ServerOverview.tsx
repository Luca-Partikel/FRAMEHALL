import { CircleCheck, CircleX } from "lucide-react";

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

/** One sentence on the checks, in words, next to the readiness badge. */
function summary(total: number, failing: number, stale: boolean): string {
  if (stale) return "Last known state.";
  if (failing === 0) return total === 1 ? "Its one check passes." : `All ${total} checks pass.`;
  return failing === 1 ? "One check fails." : `${failing} of ${total} checks fail.`;
}

/** The connected server's readiness, from Core's public endpoints. */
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
      <LoadingRegion label="Loading server status" className="flex flex-col gap-3">
        <Skeleton shape="text" className="w-48" />
        <Skeleton className="h-12" />
        <Skeleton className="h-12" />
        <Skeleton className="h-12" />
      </LoadingRegion>
    );
  }

  // A failed re-check keeps the last answer on screen, marked as out of date.
  const stale = failure ? describeError(failure) : undefined;
  const badge = stale
    ? { tone: "danger" as const, label: "Unreachable" }
    : readinessBadge[status.status];
  const checks = Object.entries(status.checks);
  const failing = checks.filter(([, check]) => check.status !== "ok").length;

  return (
    <div className="flex flex-col gap-4">
      <p className="flex flex-wrap items-center gap-3 text-body-sm text-fg-muted">
        <Badge tone={badge.tone}>{badge.label}</Badge>
        {summary(checks.length, failing, Boolean(stale))}
      </p>
      {stale && (
        <p role="alert" className="rounded-md bg-danger-subtle px-4 py-3 text-body-sm text-danger">
          {stale.title}. The details below are from the last successful check.
        </p>
      )}
      <ul aria-label="Readiness checks" className="border-t border-line">
        {checks.map(([name, check]) => {
          const ok = check.status === "ok";
          const Icon = ok ? CircleCheck : CircleX;
          return (
            <li
              key={name}
              className="flex items-baseline justify-between gap-4 border-b border-line py-3"
            >
              <span className="flex min-w-0 items-center gap-3 text-body font-medium text-fg">
                <Icon
                  aria-hidden="true"
                  className={cx("size-4 shrink-0", ok ? "text-success" : "text-danger")}
                />
                {checkLabel(name)}
              </span>
              <span className={cx("text-right text-body-sm", ok ? "text-fg-muted" : "text-danger")}>
                {ok ? "Working" : `Not working${check.detail ? ` (${check.detail})` : ""}`}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
