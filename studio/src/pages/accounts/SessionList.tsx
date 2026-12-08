import { AppWindow, Monitor, Smartphone, Tablet, Tv } from "lucide-react";
import { useTranslation } from "react-i18next";

import { type Session, useEndSession, useSessions } from "../../api/accounts";
import { useStickyError } from "../../api/use-sticky-error";
import { Badge } from "../../design-system/Badge";
import { Button } from "../../design-system/Button";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { EmptyState, ErrorState } from "../../design-system/StatePanel";
import { toast } from "../../design-system/toast-queue";
import { useFormat } from "../../i18n/format";
import { accountProblem } from "./problems";

const PLATFORM_ICONS = {
  web: Monitor,
  ios: Smartphone,
  ipados: Tablet,
  tvos: Tv,
  other: AppWindow,
} as const;

export interface SessionListProps {
  /** Another account's devices (administrators); the signed-in account's without it. */
  userId?: string;
}

/**
 * Where an account is signed in, newest activity first, with signing out a device. This
 * device is marked and keeps no button: it signs out from the account menu.
 */
export function SessionList({ userId }: SessionListProps) {
  const { t } = useTranslation();
  const sessions = useSessions(userId);
  const failure = useStickyError(sessions);

  if (!sessions.data) {
    if (failure) {
      const message = accountProblem(failure);
      return (
        <ErrorState
          title={message.title}
          description={message.description}
          code={message.code}
          retrying={sessions.isFetching}
          onRetry={() => void sessions.refetch()}
          headingLevel={3}
        />
      );
    }
    return (
      <LoadingRegion label={t("accounts.devices.loading")} className="flex flex-col gap-4">
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-full" />
      </LoadingRegion>
    );
  }

  if (sessions.data.length === 0) {
    return (
      <EmptyState
        icon={<Monitor />}
        title={t("accounts.devices.none")}
        description={t("accounts.devices.noneText")}
        headingLevel={3}
      />
    );
  }

  const sorted = [...sessions.data].sort(
    (a, b) => Number(b.current) - Number(a.current) || b.last_seen_at.localeCompare(a.last_seen_at),
  );
  return (
    <ul className="divide-y divide-line border-y border-line">
      {sorted.map((session) => (
        <SessionRow key={session.id} session={session} userId={userId} />
      ))}
    </ul>
  );
}

function SessionRow({ session, userId }: { session: Session; userId?: string }) {
  const { t } = useTranslation();
  const format = useFormat();
  const end = useEndSession(userId);
  const Icon = PLATFORM_ICONS[session.platform];
  const device = session.device_name;
  const details = [
    t(`accounts.devices.platforms.${session.platform}`),
    session.ip_address,
    t("accounts.devices.lastActive", { time: format.dateTime(session.last_seen_at) }),
  ].filter(Boolean);

  return (
    <li className="flex flex-col gap-3 py-4 sm:flex-row sm:items-center sm:gap-4">
      <div className="flex min-w-0 flex-1 items-start gap-4">
        <span
          aria-hidden="true"
          className="grid size-10 shrink-0 place-items-center rounded-md bg-surface-raised text-fg-muted"
        >
          <Icon className="size-5" />
        </span>
        <div className="flex min-w-0 flex-col gap-1">
          <p className="flex flex-wrap items-center gap-2 text-body font-medium text-fg">
            <span className="break-words">{device}</span>
            {session.current && <Badge tone="accent">{t("accounts.devices.thisDevice")}</Badge>}
          </p>
          <p className="text-body-sm text-fg-muted">{details.join(" · ")}</p>
          <p className="text-caption text-fg-subtle">
            {t("accounts.devices.signedInSince", { time: format.dateTime(session.created_at) })}
          </p>
        </div>
      </div>
      {!session.current && (
        <Button
          variant="secondary"
          size="sm"
          className="self-start sm:self-center"
          aria-label={t("accounts.devices.signOutDevice", { device })}
          isPending={end.isPending}
          pendingLabel={t("common.signingOut")}
          onPress={() => {
            end.mutate(session.id, {
              onSuccess: () => {
                toast.success(t("accounts.devices.signedOut", { device }));
              },
              onError: (error) => {
                const message = accountProblem(error);
                toast.error(message.title, message.description || undefined);
              },
            });
          }}
        >
          {t("common.signOut")}
        </Button>
      )}
    </li>
  );
}
