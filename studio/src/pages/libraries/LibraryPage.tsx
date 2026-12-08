import { ArrowLeft, Folder, Pencil, RefreshCw } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useParams } from "react-router";

import {
  isScanning,
  type Library,
  useDeleteLibrary,
  useLibrary,
  useRefreshLibraryMetadata,
  useScanLibrary,
} from "../../api/libraries";
import { useStickyError } from "../../api/use-sticky-error";
import { usePageTitle } from "../../app/use-page-title";
import { Button, LinkButton } from "../../design-system/Button";
import { ConfirmDialog } from "../../design-system/Dialog";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { ErrorState } from "../../design-system/StatePanel";
import { toast } from "../../design-system/toast-queue";
import { usePasswordGate } from "../accounts/password-gate";
import { PasswordDialog } from "../accounts/PasswordStep";
import { PageHeader } from "../PageHeader";
import { LibraryFormDialog } from "./LibraryFormDialog";
import { libraryProblem } from "./problems";
import { ScanSummary } from "./ScanStatus";
import { TitlesToCheck } from "./TitlesToCheck";

/** One library: its scan, its folders, changing and deleting it. */
export function LibraryPage() {
  const { t } = useTranslation();
  const { libraryId = "" } = useParams();
  const library = useLibrary(libraryId);
  const failure = useStickyError(library);
  usePageTitle(library.data?.name ?? t("libraries.pageTitle"));

  return (
    <>
      <div className="mb-6">
        <LinkButton
          href="/libraries"
          variant="ghost"
          size="sm"
          className="-ml-3"
          icon={<ArrowLeft aria-hidden="true" />}
        >
          {t("libraries.back")}
        </LinkButton>
      </div>
      {library.data ? (
        <LibraryDetails library={library.data} />
      ) : failure ? (
        <>
          <h1 className="sr-only">{t("libraries.pageTitle")}</h1>
          <ErrorState
            title={libraryProblem(failure).title}
            description={libraryProblem(failure).description}
            code={libraryProblem(failure).code}
            retrying={library.isFetching}
            onRetry={() => void library.refetch()}
          />
        </>
      ) : (
        <LoadingRegion label={t("libraries.loadingOne")} className="flex flex-col gap-6">
          <Skeleton className="h-16 w-64" />
          <Skeleton className="h-40 w-full max-w-3xl" />
        </LoadingRegion>
      )}
    </>
  );
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="max-w-3xl border-t border-line pt-8">
      <h2 id={id} className="text-title-3 font-semibold text-fg">
        {title}
      </h2>
      <div className="mt-4 flex flex-col gap-4">{children}</div>
    </section>
  );
}

function LibraryDetails({ library }: { library: Library }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const scan = useScanLibrary();
  const metadata = useRefreshLibraryMetadata();
  const remove = useDeleteLibrary();
  const gate = usePasswordGate();
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const scanning = isScanning(library);
  const name = library.name;

  const startScan = (full: boolean) => {
    scan.mutate(
      { libraryId: library.id, full },
      {
        onSuccess: () => {
          toast.success(t("libraries.scan.started", { name }));
        },
        onError: (error) => {
          const message = libraryProblem(error);
          toast.error(message.title, message.description || undefined);
        },
      },
    );
  };

  const refreshMetadata = () => {
    metadata.mutate(library.id, {
      onSuccess: () => {
        toast.success(t("libraries.metadata.started", { name }));
      },
      onError: (error) => {
        const message = libraryProblem(error);
        toast.error(message.title, message.description || undefined);
      },
    });
  };

  const runDelete = (repeated = false) => {
    remove.mutate(library.id, {
      onSuccess: () => {
        toast.success(t("libraries.delete.done", { name }));
        void navigate("/libraries");
      },
      onError: (error) => {
        if (
          !repeated &&
          gate.asks(error, () => {
            runDelete(true);
          })
        ) {
          return;
        }
        const message = libraryProblem(error);
        toast.error(message.title, message.description || undefined);
      },
    });
  };

  return (
    <div className="flex flex-col gap-10">
      <PageHeader
        title={name}
        description={
          <p>
            {t(`libraries.kinds.${library.kind}`)}
            {" · "}
            {t(`libraries.counts.${library.kind}`, { count: library.item_count })}
          </p>
        }
        actions={
          <Button
            variant="secondary"
            icon={<Pencil aria-hidden="true" />}
            onPress={() => {
              setEditing(true);
            }}
          >
            {t("libraries.edit")}
          </Button>
        }
      />

      <Section id="library-scan" title={t("libraries.scan.title")}>
        <ScanSummary library={library} />
        <p className="text-body-sm text-fg-muted">{t("libraries.scan.help")}</p>
        <div className="flex flex-col gap-3 sm:flex-row">
          <Button
            variant="primary"
            icon={<RefreshCw aria-hidden="true" />}
            isPending={scan.isPending && !scan.variables.full}
            pendingLabel={t("libraries.scan.starting")}
            isDisabled={scanning}
            onPress={() => {
              startScan(false);
            }}
          >
            {t("libraries.scan.now")}
          </Button>
          <Button
            variant="secondary"
            isPending={scan.isPending && scan.variables.full}
            pendingLabel={t("libraries.scan.starting")}
            isDisabled={scanning}
            onPress={() => {
              startScan(true);
            }}
          >
            {t("libraries.scan.full")}
          </Button>
        </div>
        <p className="text-caption text-fg-muted">{t("libraries.scan.fullHelp")}</p>
      </Section>

      {library.kind !== "music" && (
        <Section id="library-metadata" title={t("libraries.metadata.title")}>
          <p className="text-body-sm text-fg-muted">{t("libraries.metadata.help")}</p>
          <div>
            <Button
              variant="secondary"
              isPending={metadata.isPending}
              pendingLabel={t("libraries.metadata.starting")}
              onPress={refreshMetadata}
            >
              {t("libraries.metadata.refresh")}
            </Button>
          </div>
        </Section>
      )}

      {(library.kind === "movies" || library.kind === "shows") && (
        <Section id="library-titles" title={t("libraries.match.sectionTitle")}>
          <TitlesToCheck library={library} />
        </Section>
      )}

      <Section id="library-folders" title={t("libraries.folders.title")}>
        <p className="text-body-sm text-fg-muted">{t("libraries.folders.help")}</p>
        <ul className="flex flex-col gap-2">
          {(library.roots ?? []).map((root) => (
            <li key={root} className="flex items-center gap-3">
              <Folder aria-hidden="true" className="size-4 shrink-0 text-fg-muted" />
              <span className="min-w-0 truncate font-mono text-body-sm text-fg">{root}</span>
            </li>
          ))}
        </ul>
      </Section>

      <Section id="library-delete" title={t("libraries.delete.title")}>
        <p className="text-body-sm text-fg-muted">{t("libraries.delete.help")}</p>
        <div>
          <Button
            variant="danger"
            isPending={remove.isPending}
            pendingLabel={t("libraries.delete.deleting")}
            onPress={() => {
              setDeleting(true);
            }}
          >
            {t("libraries.delete.action")}
          </Button>
        </div>
      </Section>

      {editing && (
        <LibraryFormDialog
          library={library}
          onClose={() => {
            setEditing(false);
          }}
        />
      )}
      <ConfirmDialog
        title={t("libraries.delete.confirmTitle", { name })}
        confirmLabel={t("libraries.delete.action")}
        tone="danger"
        isOpen={deleting}
        onOpenChange={setDeleting}
        onConfirm={() => {
          runDelete();
        }}
      >
        {t("libraries.delete.confirmText")}
      </ConfirmDialog>
      <PasswordDialog gate={gate} />
    </div>
  );
}
