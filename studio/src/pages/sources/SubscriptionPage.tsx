import { ArrowLeft, Pencil, RefreshCw } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useParams } from "react-router";

import {
  type Subscription,
  type SubscriptionItem,
  type SubscriptionItemState,
  useCheckSubscription,
  useDeleteSubscription,
  useDestinations,
  useProviders,
  useSubscription,
  useSubscriptionItemAction,
  useSubscriptionItems,
  useUpdateSubscription,
} from "../../api/sources";
import { useStickyError } from "../../api/use-sticky-error";
import { usePageTitle } from "../../app/use-page-title";
import { Badge, type BadgeTone } from "../../design-system/Badge";
import { Button, LinkButton } from "../../design-system/Button";
import { ConfirmDialog } from "../../design-system/Dialog";
import { Select, SelectItem } from "../../design-system/Select";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { EmptyState, ErrorState } from "../../design-system/StatePanel";
import { Switch } from "../../design-system/Switch";
import { toast } from "../../design-system/toast-queue";
import { useFormat } from "../../i18n/format";
import { destinationName } from "./destinations";
import { sourceCodeText, sourceProblem } from "./problems";
import { SubscriptionDialog } from "./SubscriptionDialog";
import { useIntervalText } from "./subscription-rules";
import { SubscriptionBadge } from "./SubscriptionsPage";

const ITEM_STATES: readonly SubscriptionItemState[] = [
  "wanted",
  "queued",
  "unavailable",
  "skipped",
  "seen",
];

const ITEM_TONES: Record<SubscriptionItemState, BadgeTone> = {
  seen: "neutral",
  wanted: "info",
  queued: "success",
  unavailable: "warning",
  skipped: "neutral",
};

/** One subscription: its rules, its checks and the items it found. */
export function SubscriptionPage() {
  const { t } = useTranslation();
  const { subscriptionId = "" } = useParams();
  const subscription = useSubscription(subscriptionId);
  const failure = useStickyError(subscription);
  usePageTitle(subscription.data?.name ?? t("sources.subscriptions.pageTitle"));

  return (
    <div className="flex max-w-3xl flex-col gap-6">
      <div>
        <LinkButton
          href="/sources/subscriptions"
          variant="ghost"
          size="sm"
          className="-ml-3"
          icon={<ArrowLeft aria-hidden="true" />}
        >
          {t("sources.subscriptions.back")}
        </LinkButton>
      </div>
      {subscription.data ? (
        <SubscriptionDetails subscription={subscription.data} />
      ) : failure ? (
        <>
          <h2 className="sr-only">{t("sources.tabs.subscriptions")}</h2>
          <ErrorState
            title={sourceProblem(failure).title}
            description={sourceProblem(failure).description}
            code={sourceProblem(failure).code}
            retrying={subscription.isFetching}
            onRetry={() => void subscription.refetch()}
          />
        </>
      ) : (
        <LoadingRegion
          label={t("sources.subscriptions.loadingOne")}
          className="flex flex-col gap-6"
        >
          <Skeleton className="h-12 w-64" />
          <Skeleton className="h-40 w-full" />
        </LoadingRegion>
      )}
    </div>
  );
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="border-t border-line pt-8">
      <h3 id={id} className="text-title-3 font-semibold text-fg">
        {title}
      </h3>
      <div className="mt-4 flex flex-col gap-4">{children}</div>
    </section>
  );
}

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 sm:flex-row sm:gap-4">
      <dt className="shrink-0 text-body-sm text-fg-muted sm:w-44">{term}</dt>
      <dd className="min-w-0 text-body-sm break-words text-fg">{children}</dd>
    </div>
  );
}

function SubscriptionDetails({ subscription }: { subscription: Subscription }) {
  const { t } = useTranslation();
  const format = useFormat();
  const navigate = useNavigate();
  const intervalText = useIntervalText();
  const providers = useProviders();
  const destinations = useDestinations();
  const check = useCheckSubscription(subscription.id);
  const update = useUpdateSubscription(subscription.id);
  const remove = useDeleteSubscription();
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const provider = providers.data?.find((p) => p.id === subscription.provider_id);
  const destination = destinations.data?.find(
    (d) =>
      d.path === subscription.destination ||
      (subscription.destination === null && d.kind === "downloads"),
  );
  const name = subscription.name;

  const showError = (error: unknown) => {
    const message = sourceProblem(error);
    toast.error(message.title, message.description || undefined);
  };

  const checkNow = () => {
    check.mutate(undefined, {
      onSuccess: () => {
        toast.success(t("sources.subscriptions.checkStarted", { name }));
      },
      onError: showError,
    });
  };

  const setEnabled = (enabled: boolean) => {
    update.mutate(
      { enabled },
      {
        onSuccess: () => {
          toast.success(
            enabled
              ? t("sources.subscriptions.resumed", { name })
              : t("sources.subscriptions.paused", { name }),
          );
        },
        onError: showError,
      },
    );
  };

  const runDelete = () => {
    remove.mutate(subscription.id, {
      onSuccess: () => {
        toast.success(t("sources.subscriptions.deleted", { name }));
        void navigate("/sources/subscriptions");
      },
      onError: showError,
    });
  };

  const source =
    subscription.kind === "search"
      ? [subscription.query?.text, subscription.query?.channel].filter(Boolean).join(" · ")
      : (subscription.url ?? "");

  let status: string;
  if (subscription.checking) status = t("sources.subscriptions.status.checking");
  else if (subscription.last_checked_at) {
    status = t("sources.subscriptions.status.checked", {
      time: format.dateTime(subscription.last_checked_at),
      next: format.dateTime(subscription.next_check_at),
    });
  } else {
    status = t("sources.subscriptions.status.never", {
      next: format.dateTime(subscription.next_check_at),
    });
  }

  return (
    <div className="flex flex-col gap-10">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 flex-col gap-2">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="text-title-1 font-semibold break-words text-fg">{name}</h2>
            <SubscriptionBadge subscription={subscription} />
          </div>
          {subscription.title && subscription.title !== name && (
            <p className="text-body text-fg-muted">{subscription.title}</p>
          )}
        </div>
        <div className="flex shrink-0 flex-wrap gap-3">
          <Button
            variant="secondary"
            icon={<Pencil aria-hidden="true" />}
            isDisabled={!providers.data}
            onPress={() => {
              setEditing(true);
            }}
          >
            {t("sources.subscriptions.edit")}
          </Button>
          <Button
            variant="primary"
            icon={<RefreshCw aria-hidden="true" />}
            isDisabled={subscription.checking || !subscription.enabled}
            isPending={check.isPending}
            pendingLabel={t("sources.subscriptions.checkStarting")}
            onPress={checkNow}
          >
            {t("sources.subscriptions.check")}
          </Button>
        </div>
      </div>

      <div className="flex flex-col gap-3">
        <p role="status" className="text-body text-fg-muted">
          {status}
        </p>
        {subscription.last_error && (
          <p className="text-body-sm text-danger">
            {t("sources.subscriptions.lastError", {
              reason: sourceCodeText(subscription.last_error),
            })}
          </p>
        )}
        {subscription.paused_reason === "owner_lost" && (
          <p className="text-body-sm text-warning">{t("sources.subscriptions.ownerLost")}</p>
        )}
        <Switch
          isSelected={subscription.enabled}
          isDisabled={update.isPending}
          onChange={setEnabled}
        >
          {t("sources.subscriptions.automatic")}
        </Switch>
      </div>

      <dl className="flex flex-col gap-3">
        <Fact term={t("sources.subscriptions.facts.provider")}>
          {provider?.name ?? subscription.provider_id}
          {" · "}
          {t(`sources.subscriptions.kinds.${subscription.kind}`)}
        </Fact>
        <Fact term={t("sources.subscriptions.facts.source")}>{source}</Fact>
        <Fact term={t("sources.subscriptions.facts.mode")}>
          {t(`sources.subscriptions.modes.${subscription.import_mode}.label`)}
          {subscription.import_mode === "new" &&
            subscription.since &&
            ` (${new Intl.DateTimeFormat(format.locale, { dateStyle: "medium" }).format(
              new Date(`${subscription.since}T00:00:00`),
            )})`}
        </Fact>
        <Fact term={t("sources.subscriptions.facts.interval")}>
          {intervalText(subscription.interval_minutes)}
        </Fact>
        <Fact term={t("sources.subscriptions.facts.destination")}>
          {destination ? destinationName(destination) : (subscription.destination ?? "")}
        </Fact>
        {subscription.rights_basis && (
          <Fact term={t("sources.subscriptions.facts.rights")}>
            {t("sources.downloads.rightsRecorded", {
              basis: t(`sources.rights.${subscription.rights_basis}.label`),
              user: subscription.rights_recorded_by ?? "",
            })}
          </Fact>
        )}
      </dl>

      <ItemsSection subscription={subscription} />

      <Section id="subscription-delete" title={t("sources.subscriptions.delete.title")}>
        <p className="text-body-sm text-fg-muted">{t("sources.subscriptions.delete.help")}</p>
        <div>
          <Button
            variant="danger"
            isPending={remove.isPending}
            pendingLabel={t("sources.subscriptions.delete.deleting")}
            onPress={() => {
              setDeleting(true);
            }}
          >
            {t("sources.subscriptions.delete.action")}
          </Button>
        </div>
      </Section>

      {editing && providers.data && (
        <SubscriptionDialog
          providers={providers.data}
          subscription={subscription}
          onClose={() => {
            setEditing(false);
          }}
        />
      )}
      <ConfirmDialog
        title={t("sources.subscriptions.delete.confirmTitle", { name })}
        confirmLabel={t("sources.subscriptions.delete.action")}
        tone="danger"
        isOpen={deleting}
        onOpenChange={setDeleting}
        onConfirm={runDelete}
      >
        {t("sources.subscriptions.delete.confirmText")}
      </ConfirmDialog>
    </div>
  );
}

function ItemsSection({ subscription }: { subscription: Subscription }) {
  const { t } = useTranslation();
  const [filter, setFilter] = useState<SubscriptionItemState | "all">("all");
  const items = useSubscriptionItems(subscription, filter === "all" ? [] : [filter]);
  const failure = useStickyError(items);
  const action = useSubscriptionItemAction(subscription.id);

  const run = (item: SubscriptionItem, kind: "select" | "skip") => {
    const title = item.title ?? item.external_id;
    action.mutate(
      { itemId: item.id, action: kind },
      {
        onSuccess: () => {
          toast.success(t(`sources.subscriptions.items.done.${kind}`, { title }));
        },
        onError: (error) => {
          const message = sourceProblem(error);
          toast.error(message.title, message.description || undefined);
        },
      },
    );
  };

  let body;
  if (!items.data) {
    body = failure ? (
      <ErrorState
        headingLevel={4}
        title={sourceProblem(failure).title}
        description={sourceProblem(failure).description}
        code={sourceProblem(failure).code}
        retrying={items.isFetching}
        onRetry={() => void items.refetch()}
      />
    ) : (
      <LoadingRegion label={t("sources.subscriptions.items.loading")}>
        <Skeleton className="h-16 w-full" />
      </LoadingRegion>
    );
  } else if (items.data.items.length === 0) {
    body = (
      <EmptyState
        headingLevel={4}
        title={
          filter === "all"
            ? t("sources.subscriptions.items.empty")
            : t("sources.subscriptions.items.emptyFilter")
        }
        description={filter === "all" ? t("sources.subscriptions.items.emptyText") : undefined}
      />
    );
  } else {
    body = (
      <ul className="divide-y divide-line border-y border-line">
        {items.data.items.map((item) => (
          <ItemRow
            key={item.id}
            item={item}
            busy={action.isPending && action.variables.itemId === item.id}
            onAction={(kind) => {
              run(item, kind);
            }}
          />
        ))}
      </ul>
    );
  }

  return (
    <Section id="subscription-items" title={t("sources.subscriptions.items.title")}>
      <p className="text-body-sm text-fg-muted">{t("sources.subscriptions.items.help")}</p>
      <Select
        label={t("sources.subscriptions.items.filter")}
        value={filter}
        onChange={(key) => {
          setFilter(key as SubscriptionItemState | "all");
        }}
        className="sm:w-72"
      >
        {[
          <SelectItem key="all" id="all">
            {t("sources.subscriptions.items.all")}
          </SelectItem>,
          ...ITEM_STATES.map((state) => (
            <SelectItem key={state} id={state}>
              {t(`sources.subscriptions.items.states.${state}`)}
            </SelectItem>
          )),
        ]}
      </Select>
      {body}
    </Section>
  );
}

function ItemRow({
  item,
  busy,
  onAction,
}: {
  item: SubscriptionItem;
  busy: boolean;
  onAction: (kind: "select" | "skip") => void;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const title = item.title ?? item.external_id;
  const canSelect = item.download_id === null && item.state !== "queued";
  const canSkip = item.download_id === null && (item.state === "wanted" || item.state === "seen");
  return (
    <li className="flex flex-col gap-3 py-4 sm:flex-row sm:items-start">
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <h4 className="text-body font-medium break-words text-fg">{title}</h4>
          <Badge tone={ITEM_TONES[item.state]}>
            {t(`sources.subscriptions.items.states.${item.state}`)}
          </Badge>
        </div>
        {item.published_at && (
          <p className="text-body-sm text-fg-muted">
            {t("sources.subscriptions.items.published", {
              time: format.dateTime(item.published_at),
            })}
          </p>
        )}
        {item.detail && (item.state === "unavailable" || item.state === "skipped") && (
          <p className="text-body-sm text-fg-muted">{sourceCodeText(item.detail)}</p>
        )}
      </div>
      {(canSelect || canSkip) && (
        <div className="flex shrink-0 flex-wrap gap-2">
          {canSelect && (
            <Button
              size="sm"
              variant="secondary"
              isDisabled={busy}
              aria-label={t("sources.subscriptions.items.selectFor", { title })}
              onPress={() => {
                onAction("select");
              }}
            >
              {t("sources.subscriptions.items.select")}
            </Button>
          )}
          {canSkip && (
            <Button
              size="sm"
              variant="ghost"
              isDisabled={busy}
              aria-label={t("sources.subscriptions.items.skipFor", { title })}
              onPress={() => {
                onAction("skip");
              }}
            >
              {t("sources.subscriptions.items.skip")}
            </Button>
          )}
        </div>
      )}
    </li>
  );
}
