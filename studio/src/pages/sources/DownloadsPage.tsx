import { Download as DownloadIcon } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type Download,
  type DownloadAction,
  type DownloadState,
  useDestinations,
  useDownloadAction,
  useDownloads,
  useProviders,
} from "../../api/sources";
import { useStickyError } from "../../api/use-sticky-error";
import { usePageTitle } from "../../app/use-page-title";
import { Badge, type BadgeTone } from "../../design-system/Badge";
import { Button, LinkButton } from "../../design-system/Button";
import { ConfirmDialog } from "../../design-system/Dialog";
import { ProgressBar } from "../../design-system/ProgressBar";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { Spinner } from "../../design-system/Spinner";
import { EmptyState, ErrorState } from "../../design-system/StatePanel";
import { toast } from "../../design-system/toast-queue";
import { destinationName } from "./destinations";
import { useMediaFormat } from "./format";
import { sourceCodeText, sourceProblem } from "./problems";

const TONES: Record<DownloadState, BadgeTone> = {
  queued: "neutral",
  running: "info",
  paused: "neutral",
  retry_scheduled: "warning",
  succeeded: "success",
  failed: "danger",
  cancelled: "neutral",
};

/** What each state allows, in the order the buttons appear. */
const ACTIONS: Record<DownloadState, readonly DownloadAction[]> = {
  queued: ["pause", "cancel"],
  running: ["pause", "cancel"],
  paused: ["resume", "cancel"],
  retry_scheduled: ["retry", "cancel"],
  succeeded: [],
  failed: ["retry"],
  cancelled: ["retry"],
};

/** Every download, newest first, with its progress and controls. */
export function DownloadsPage() {
  const { t } = useTranslation();
  usePageTitle(t("sources.downloads.pageTitle"));
  const downloads = useDownloads();
  const failure = useStickyError(downloads);
  const action = useDownloadAction();
  const [cancelling, setCancelling] = useState<Download | null>(null);

  // The list owns the requests: a cancel is confirmed in a dialog that closes at once.
  const run = (download: Download, kind: DownloadAction) => {
    action.mutate(
      { downloadId: download.id, action: kind },
      {
        onSuccess: (changed) => {
          toast.success(t(`sources.downloads.done.${kind}`, { title: changed.title }));
        },
        onError: (error) => {
          const message = sourceProblem(error);
          toast.error(message.title, message.description || undefined);
        },
      },
    );
  };

  if (!downloads.data) {
    return failure ? (
      <ErrorState
        title={sourceProblem(failure).title}
        description={sourceProblem(failure).description}
        code={sourceProblem(failure).code}
        retrying={downloads.isFetching}
        onRetry={() => void downloads.refetch()}
      />
    ) : (
      <LoadingRegion label={t("sources.downloads.loading")} className="flex flex-col gap-4">
        <Skeleton className="h-20 w-full max-w-3xl" />
        <Skeleton className="h-20 w-full max-w-3xl" />
      </LoadingRegion>
    );
  }

  const items = downloads.data.items;
  return (
    <div className="max-w-3xl">
      <h2 className="sr-only">{t("sources.tabs.downloads")}</h2>
      {items.length === 0 ? (
        <EmptyState
          icon={<DownloadIcon />}
          title={t("sources.downloads.empty")}
          description={t("sources.downloads.emptyText")}
          action={
            <LinkButton href="/sources" variant="primary">
              {t("sources.downloads.find")}
            </LinkButton>
          }
        />
      ) : (
        <ul className="divide-y divide-line border-y border-line">
          {items.map((download) => (
            <DownloadRow
              key={download.id}
              download={download}
              busy={action.isPending && action.variables.downloadId === download.id}
              onAction={(kind) => {
                if (kind === "cancel") setCancelling(download);
                else run(download, kind);
              }}
            />
          ))}
        </ul>
      )}
      <ConfirmDialog
        title={t("sources.downloads.cancelTitle", { title: cancelling?.title ?? "" })}
        confirmLabel={t("sources.downloads.actions.cancel")}
        cancelLabel={t("sources.downloads.keep")}
        tone="danger"
        isOpen={cancelling !== null}
        onOpenChange={(open) => {
          if (!open) setCancelling(null);
        }}
        onConfirm={() => {
          if (cancelling) run(cancelling, "cancel");
        }}
      >
        {t("sources.downloads.cancelText")}
      </ConfirmDialog>
    </div>
  );
}

function DownloadRow({
  download,
  busy,
  onAction,
}: {
  download: Download;
  busy: boolean;
  onAction: (action: DownloadAction) => void;
}) {
  const { t } = useTranslation();
  const format = useMediaFormat();
  const providers = useProviders();
  const destinations = useDestinations();
  const provider = providers.data?.find((p) => p.id === download.provider_id);
  const destination = destinations.data?.find((d) => d.path === download.destination);
  const facts = [
    provider?.name ?? download.provider_id,
    destination ? destinationName(destination) : download.destination,
    format.dateTime(download.created_at),
  ];
  const total = download.bytes_total ?? download.expected_bytes;

  return (
    <li className="flex flex-col gap-3 py-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-body font-medium break-words text-fg">{download.title}</h3>
            <Badge tone={TONES[download.state]}>
              {t(`sources.downloads.states.${download.state}`)}
            </Badge>
          </div>
          <p className="text-body-sm text-fg-muted">{facts.join(" · ")}</p>
          {download.state === "retry_scheduled" && download.next_attempt_at && (
            <p className="text-body-sm text-fg-muted">
              {t("sources.downloads.nextAttempt", {
                time: format.dateTime(download.next_attempt_at),
              })}
            </p>
          )}
          {download.failure && download.state !== "succeeded" && (
            <p className="text-body-sm text-danger">{sourceCodeText(download.failure.code)}</p>
          )}
          {download.state === "succeeded" && download.relative_path && (
            <p className="text-body-sm break-all text-fg-muted">
              {t("sources.downloads.savedAs", { path: download.relative_path })}
            </p>
          )}
          {download.rights_basis && (
            <p className="text-caption text-fg-muted">
              {t("sources.downloads.rightsRecorded", {
                basis: t(`sources.rights.${download.rights_basis}.label`),
                user: download.rights_recorded_by ?? "",
              })}
            </p>
          )}
        </div>
        {ACTIONS[download.state].length > 0 && (
          <div className="flex shrink-0 flex-wrap gap-2">
            {ACTIONS[download.state].map((kind) => (
              <Button
                key={kind}
                size="sm"
                variant={kind === "cancel" ? "ghost" : "secondary"}
                isDisabled={busy}
                onPress={() => {
                  onAction(kind);
                }}
                aria-label={t(`sources.downloads.actionsFor.${kind}`, { title: download.title })}
              >
                {t(`sources.downloads.actions.${kind}`)}
              </Button>
            ))}
          </div>
        )}
      </div>
      {download.state === "running" &&
        (total ? (
          <ProgressBar
            label={download.title}
            value={download.bytes_done}
            maxValue={total}
            valueText={t("sources.downloads.progress", {
              done: format.size(download.bytes_done),
              total: format.size(total),
            })}
          />
        ) : (
          <div className="flex items-center gap-2 text-caption text-fg-muted">
            <Spinner label={download.title} />
            <span>
              {t("sources.downloads.progressUnknown", { done: format.size(download.bytes_done) })}
            </span>
          </div>
        ))}
    </li>
  );
}
