import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type { Library } from "../../api/libraries";
import {
  isJobDone,
  type Job,
  metadataKeys,
  type TitleToCheck,
  TITLES_TO_CHECK_MAX,
  useJob,
  useTitlesToCheck,
} from "../../api/metadata";
import { Badge } from "../../design-system/Badge";
import { Button } from "../../design-system/Button";
import { Skeleton } from "../../design-system/Skeleton";
import { ErrorState } from "../../design-system/StatePanel";
import { toast } from "../../design-system/toast-queue";
import { MatchDialog, type MatchSubject } from "./MatchDialog";
import { matchProblem } from "./match-problems";

interface Running {
  jobId: string;
  itemId: string;
  title: string;
}

/** Movies and shows that FRAMEHALL could not match for sure, with a way to fix each. */
export function TitlesToCheck({ library }: { library: Library }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const titles = useTitlesToCheck(library.id);
  const [checking, setChecking] = useState<MatchSubject | null>(null);
  const [running, setRunning] = useState<Running[]>([]);
  const finished = useRef(new Set<string>());

  const onFinished = (jobId: string, title: string, state: Job["state"] | "lost") => {
    // StrictMode runs effects twice in development: announce every job once.
    if (finished.current.has(jobId)) return;
    finished.current.add(jobId);
    setRunning((jobs) => jobs.filter((job) => job.jobId !== jobId));
    if (state === "succeeded") toast.success(t("libraries.match.done", { title }));
    else toast.error(t("libraries.match.failed", { title }));
    void queryClient.invalidateQueries({ queryKey: metadataKeys.items });
  };

  let body;
  if (titles.data) {
    const items = titles.data.items;
    body =
      items.length === 0 ? (
        <p className="text-body-sm text-fg-muted">{t("libraries.match.none")}</p>
      ) : (
        <>
          <ul className="divide-y divide-line border-y border-line">
            {items.map((item) => (
              <TitleRow
                key={item.id}
                item={item}
                isRunning={running.some((job) => job.itemId === item.id)}
                onCheck={(subject) => {
                  setChecking(subject);
                }}
              />
            ))}
          </ul>
          {titles.data.next_cursor !== null && (
            <p className="text-caption text-fg-muted">
              {t("libraries.match.more", { count: TITLES_TO_CHECK_MAX })}
            </p>
          )}
        </>
      );
  } else if (titles.error) {
    const failure = matchProblem(titles.error);
    body = (
      <ErrorState
        headingLevel={3}
        title={failure.title}
        description={failure.description}
        code={failure.code}
        retrying={titles.isFetching}
        onRetry={() => void titles.refetch()}
      />
    );
  } else {
    body = <Skeleton className="h-24 w-full" />;
  }

  return (
    <>
      <p className="text-body-sm text-fg-muted">{t("libraries.match.help")}</p>
      {body}
      {running.map((job) => (
        <JobWatcher key={job.jobId} job={job} onFinished={onFinished} />
      ))}
      {checking && (
        <MatchDialog
          item={checking}
          onClose={() => {
            setChecking(null);
          }}
          onStarted={(jobId) => {
            toast.success(t("libraries.match.started", { title: checking.title }));
            setRunning((jobs) => [...jobs, { jobId, itemId: checking.id, title: checking.title }]);
          }}
        />
      )}
    </>
  );
}

function TitleRow({
  item,
  isRunning,
  onCheck,
}: {
  item: TitleToCheck;
  isRunning: boolean;
  onCheck: (subject: MatchSubject) => void;
}) {
  const { t } = useTranslation();
  if (item.kind !== "movie" && item.kind !== "show") return null;
  const kind = item.kind;
  const name =
    item.year === null
      ? item.title
      : t("libraries.match.titleYear", { title: item.title, year: item.year });
  return (
    <li className="flex flex-col gap-3 py-4 sm:flex-row sm:items-center">
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <h3 className="text-body font-medium break-words text-fg">{name}</h3>
        <div className="flex flex-wrap gap-2">
          <Badge>{t(`libraries.match.kinds.${kind}`)}</Badge>
          {isRunning ? (
            <Badge tone="info">{t("libraries.match.running")}</Badge>
          ) : item.metadata_state === "needs_confirmation" ? (
            <Badge tone="warning">{t("libraries.match.states.needs_confirmation")}</Badge>
          ) : (
            <Badge tone="neutral">{t("libraries.match.states.unmatched")}</Badge>
          )}
        </div>
      </div>
      <div className="shrink-0">
        <Button
          variant="secondary"
          aria-label={t("libraries.match.checkItem", { title: name })}
          isDisabled={isRunning}
          onPress={() => {
            onCheck({ id: item.id, title: item.title, year: item.year, kind });
          }}
        >
          {t("libraries.match.check")}
        </Button>
      </div>
    </li>
  );
}

/** Follows one match job and reports when it ends. */
function JobWatcher({
  job,
  onFinished,
}: {
  job: Running;
  onFinished: (jobId: string, title: string, state: Job["state"] | "lost") => void;
}) {
  const query = useJob(job.jobId);
  const state =
    query.data && isJobDone(query.data) ? query.data.state : query.error ? "lost" : null;
  const { jobId, title } = job;
  useEffect(() => {
    if (state) onFinished(jobId, title, state);
  }, [state, jobId, title, onFinished]);
  return null;
}
