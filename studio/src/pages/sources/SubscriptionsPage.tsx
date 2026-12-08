import { BellPlus, ChevronRight, Rss } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import { type Subscription, useProviders, useSubscriptions } from "../../api/sources";
import { useStickyError } from "../../api/use-sticky-error";
import { usePageTitle } from "../../app/use-page-title";
import { Badge } from "../../design-system/Badge";
import { Button } from "../../design-system/Button";
import { cx } from "../../design-system/cx";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { EmptyState, ErrorState } from "../../design-system/StatePanel";
import { sourceProblem } from "./problems";
import { SubscriptionDialog } from "./SubscriptionDialog";
import { useIntervalText } from "./subscription-rules";

/** Playlists, channels and saved searches FRAMEHALL checks for new items. */
export function SubscriptionsPage() {
  const { t } = useTranslation();
  usePageTitle(t("sources.subscriptions.pageTitle"));
  const subscriptions = useSubscriptions();
  const providers = useProviders();
  const failure = useStickyError(subscriptions);
  const navigate = useNavigate();
  const [adding, setAdding] = useState(false);

  const add = (
    <Button
      variant="primary"
      icon={<BellPlus aria-hidden="true" />}
      isDisabled={!providers.data}
      onPress={() => {
        setAdding(true);
      }}
    >
      {t("sources.subscriptions.add")}
    </Button>
  );

  let body;
  if (!subscriptions.data) {
    body = failure ? (
      <ErrorState
        title={sourceProblem(failure).title}
        description={sourceProblem(failure).description}
        code={sourceProblem(failure).code}
        retrying={subscriptions.isFetching}
        onRetry={() => void subscriptions.refetch()}
      />
    ) : (
      <LoadingRegion label={t("sources.subscriptions.loading")} className="flex flex-col gap-4">
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-full" />
      </LoadingRegion>
    );
  } else if (subscriptions.data.items.length === 0) {
    body = (
      <EmptyState
        icon={<Rss />}
        title={t("sources.subscriptions.empty")}
        description={t("sources.subscriptions.emptyText")}
        action={add}
      />
    );
  } else {
    body = (
      <>
        <div className="mb-6 flex justify-end">{add}</div>
        <ul className="divide-y divide-line border-y border-line">
          {subscriptions.data.items.map((subscription) => (
            <SubscriptionRow key={subscription.id} subscription={subscription} />
          ))}
        </ul>
      </>
    );
  }

  return (
    <div className="max-w-3xl">
      <h2 className="sr-only">{t("sources.tabs.subscriptions")}</h2>
      {body}
      {adding && providers.data && (
        <SubscriptionDialog
          providers={providers.data}
          onClose={() => {
            setAdding(false);
          }}
          onSaved={(subscription) => {
            void navigate(`/sources/subscriptions/${subscription.id}`);
          }}
        />
      )}
    </div>
  );
}

/** A short label for a subscription that needs attention or is busy. */
export function SubscriptionBadge({ subscription }: { subscription: Subscription }) {
  const { t } = useTranslation();
  if (subscription.paused_reason) {
    return <Badge tone="warning">{t("sources.subscriptions.state.ownerLost")}</Badge>;
  }
  if (!subscription.enabled) {
    return <Badge tone="neutral">{t("sources.subscriptions.state.paused")}</Badge>;
  }
  if (subscription.checking) {
    return <Badge tone="info">{t("sources.subscriptions.state.checking")}</Badge>;
  }
  if (subscription.last_error) {
    return <Badge tone="danger">{t("sources.subscriptions.state.problem")}</Badge>;
  }
  return null;
}

function SubscriptionRow({ subscription }: { subscription: Subscription }) {
  const { t } = useTranslation();
  const intervalText = useIntervalText();
  const providers = useProviders();
  const provider = providers.data?.find((p) => p.id === subscription.provider_id);
  const waiting = subscription.items.wanted ?? 0;
  const downloaded = subscription.items.queued ?? 0;
  return (
    <li>
      <Link
        to={`/sources/subscriptions/${subscription.id}`}
        className={cx(
          "-mx-2 flex items-center gap-4 rounded-md px-2 py-3.5 outline-none",
          "transition-colors duration-(--duration-fast) ease-standard hover:bg-fill focus-visible:ring-2 focus-visible:ring-focus",
        )}
      >
        <span className="flex min-w-0 flex-1 flex-col gap-1">
          <span className="flex flex-wrap items-center gap-2">
            <span className="truncate text-body font-medium text-fg">{subscription.name}</span>
            <SubscriptionBadge subscription={subscription} />
          </span>
          <span className="text-body-sm text-fg-muted">
            {[
              provider?.name ?? subscription.provider_id,
              t(`sources.subscriptions.kinds.${subscription.kind}`),
              intervalText(subscription.interval_minutes),
            ].join(" · ")}
          </span>
          <span className="text-caption text-fg-muted">
            {t("sources.subscriptions.counts", {
              downloaded,
              waiting,
            })}
          </span>
        </span>
        <ChevronRight aria-hidden="true" className="size-5 shrink-0 text-fg-subtle" />
      </Link>
    </li>
  );
}
