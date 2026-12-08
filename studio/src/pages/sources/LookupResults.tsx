import { Download as DownloadIcon } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { usePermissions } from "../../api/permissions";
import { type FoundItem, type Provider, useTask } from "../../api/sources";
import { useStickyError } from "../../api/use-sticky-error";
import { Badge } from "../../design-system/Badge";
import { Button, LinkButton } from "../../design-system/Button";
import { Spinner } from "../../design-system/Spinner";
import { EmptyState, ErrorState } from "../../design-system/StatePanel";
import { DownloadDialog } from "./DownloadDialog";
import { useMediaFormat } from "./format";
import {
  isUnavailableReason,
  sourceCodeText,
  sourceProblem,
  taskErrorReason,
  unavailableText,
} from "./problems";

export interface LookupResultsProps {
  taskId: string;
  providers: readonly Provider[];
  /** Runs the same lookup again (after a failure). */
  onRetry?: () => void;
}

/** What a lookup or search found, followed until Core has the answer. */
export function LookupResults({ taskId, providers, onRetry }: LookupResultsProps) {
  const { t } = useTranslation();
  const task = useTask(taskId);
  const failure = useStickyError(task);
  const [downloading, setDownloading] = useState<FoundItem | null>(null);
  const data = task.data;
  const provider = providers.find((p) => p.id === data?.provider_id);

  let body;
  if (!data) {
    body = failure ? (
      <ErrorState
        headingLevel={3}
        title={sourceProblem(failure).title}
        description={sourceProblem(failure).description}
        code={sourceProblem(failure).code}
        retrying={task.isFetching}
        onRetry={() => void task.refetch()}
      />
    ) : (
      <Waiting />
    );
  } else if (data.state === "queued" || data.state === "running") {
    body = <Waiting />;
  } else if (data.state === "failed") {
    const code = data.error?.code ?? "unknown";
    const reason = taskErrorReason(data.error);
    // The provider's own reason (a bot check, a private video) does not change on a retry.
    const lasting = code === "item_unavailable" && isUnavailableReason(reason);
    body = (
      <ErrorState
        headingLevel={3}
        title={t("sources.results.failed")}
        description={lasting ? unavailableText(reason, provider?.name) : sourceCodeText(code)}
        code={code}
        onRetry={lasting ? undefined : onRetry}
      />
    );
  } else if (!data.items || data.items.length === 0) {
    body = (
      <EmptyState
        headingLevel={3}
        title={t("sources.results.none")}
        description={t("sources.results.noneText")}
      />
    );
  } else {
    body = (
      <>
        {data.total !== null && data.total !== undefined && data.total > data.items.length && (
          <p className="text-body-sm text-fg-muted">
            {t("sources.results.partial", { shown: data.items.length, total: data.total })}
          </p>
        )}
        <ul className="divide-y divide-line border-y border-line">
          {data.items.map((found) => (
            <ResultRow
              key={found.external_id}
              item={found}
              onDownload={() => {
                setDownloading(found);
              }}
            />
          ))}
        </ul>
        {provider?.attribution && (
          <p className="text-caption text-fg-muted">{provider.attribution}</p>
        )}
      </>
    );
  }

  return (
    <section aria-labelledby="find-results" className="flex flex-col gap-4">
      <h2 id="find-results" className="text-title-3 font-semibold text-fg">
        {t("sources.results.title")}
      </h2>
      {body}
      {downloading && data && (
        <DownloadDialog
          taskId={data.id}
          item={downloading}
          provider={provider}
          onClose={() => {
            setDownloading(null);
          }}
        />
      )}
    </section>
  );
}

function Waiting() {
  const { t } = useTranslation();
  return (
    <div role="status" className="flex items-center gap-3 text-body text-fg-muted">
      <Spinner label={t("sources.results.waiting")} />
      <span>{t("sources.results.waitingText")}</span>
    </div>
  );
}

function ResultRow({ item, onDownload }: { item: FoundItem; onDownload: () => void }) {
  const { t } = useTranslation();
  const format = useMediaFormat();
  const permissions = usePermissions();
  const facts = [
    item.channel,
    item.series && item.series !== item.title ? item.series : null,
    item.duration_seconds ? format.duration(item.duration_seconds) : null,
    item.published_at ? format.dateTime(item.published_at) : null,
    item.size_bytes ? format.size(item.size_bytes) : null,
  ].filter((fact): fact is string => Boolean(fact));
  const reason = item.download.reason;
  const canAsk = item.download.permitted || reason === "rights_basis_required";

  return (
    <li className="flex flex-col gap-3 py-4 sm:flex-row sm:items-start">
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <h3 className="text-body font-medium break-words text-fg">{item.title}</h3>
        {facts.length > 0 && <p className="text-body-sm text-fg-muted">{facts.join(" · ")}</p>}
        <div className="flex flex-wrap gap-2">
          {item.kind === "audio" && <Badge>{t("sources.results.audio")}</Badge>}
          {item.available_until && (
            <Badge tone="info">
              {t("sources.results.until", { date: format.dateTime(item.available_until) })}
            </Badge>
          )}
        </div>
        {!item.download.permitted && (
          <p className="text-body-sm text-fg-muted">{t(`sources.reasons.${reason}`)}</p>
        )}
        {reason === "private_copy_not_confirmed" && permissions?.has("sources.configure") && (
          <div>
            <LinkButton href="/sources/providers" variant="ghost" size="sm" className="-ml-3">
              {t("sources.results.openProviders")}
            </LinkButton>
          </div>
        )}
      </div>
      {canAsk && (
        <div className="shrink-0">
          <Button
            variant="secondary"
            icon={<DownloadIcon aria-hidden="true" />}
            onPress={onDownload}
            aria-label={t("sources.results.downloadItem", { title: item.title })}
          >
            {t("sources.results.download")}
          </Button>
        </div>
      )}
    </li>
  );
}
