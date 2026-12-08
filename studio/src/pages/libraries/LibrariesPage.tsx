import { ChevronRight, FolderPlus, Library as LibraryIcon } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import { type Library, useLibraries } from "../../api/libraries";
import { useStickyError } from "../../api/use-sticky-error";
import { usePageTitle } from "../../app/use-page-title";
import { Button } from "../../design-system/Button";
import { cx } from "../../design-system/cx";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { EmptyState, ErrorState } from "../../design-system/StatePanel";
import { PageHeader } from "../PageHeader";
import { KIND_ICONS } from "./kinds";
import { LibraryFormDialog } from "./LibraryFormDialog";
import { libraryProblem } from "./problems";
import { ScanBadge } from "./ScanStatus";

/** Every library, and adding one (WP-F6). */
export function LibrariesPage() {
  const { t } = useTranslation();
  usePageTitle(t("libraries.pageTitle"));
  const libraries = useLibraries();
  const failure = useStickyError(libraries);
  const navigate = useNavigate();
  const [adding, setAdding] = useState(false);

  const add = (
    <Button
      variant="primary"
      icon={<FolderPlus aria-hidden="true" />}
      onPress={() => {
        setAdding(true);
      }}
    >
      {t("libraries.add")}
    </Button>
  );

  return (
    <>
      <PageHeader
        title={t("libraries.title")}
        description={<p>{t("libraries.description")}</p>}
        actions={libraries.data && libraries.data.length > 0 ? add : undefined}
      />
      <div className="max-w-3xl">
        {libraries.data ? (
          libraries.data.length === 0 ? (
            <EmptyState
              icon={<LibraryIcon />}
              title={t("libraries.empty")}
              description={t("libraries.emptyText")}
              action={add}
            />
          ) : (
            <ul className="divide-y divide-line border-y border-line">
              {libraries.data.map((library) => (
                <LibraryRow key={library.id} library={library} />
              ))}
            </ul>
          )
        ) : failure ? (
          <ErrorState
            title={libraryProblem(failure).title}
            description={libraryProblem(failure).description}
            code={libraryProblem(failure).code}
            retrying={libraries.isFetching}
            onRetry={() => void libraries.refetch()}
          />
        ) : (
          <LoadingRegion label={t("libraries.loading")} className="flex flex-col gap-4">
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-16 w-full" />
          </LoadingRegion>
        )}
      </div>
      {adding && (
        <LibraryFormDialog
          onClose={() => {
            setAdding(false);
          }}
          onSaved={(library) => {
            void navigate(`/libraries/${library.id}`);
          }}
        />
      )}
    </>
  );
}

function LibraryRow({ library }: { library: Library }) {
  const { t } = useTranslation();
  const Icon = KIND_ICONS[library.kind];
  return (
    <li>
      <Link
        to={`/libraries/${library.id}`}
        className={cx(
          "-mx-2 flex items-center gap-4 rounded-md px-2 py-3.5 outline-none",
          "transition-colors duration-(--duration-fast) ease-standard hover:bg-fill focus-visible:ring-2 focus-visible:ring-focus",
        )}
      >
        <span className="grid size-11 shrink-0 place-items-center rounded-md bg-surface-raised text-fg-muted ring-1 ring-line ring-inset">
          <Icon aria-hidden="true" className="size-5" />
        </span>
        <span className="flex min-w-0 flex-1 flex-col gap-1">
          <span className="flex flex-wrap items-center gap-2">
            <span className="truncate text-body font-medium text-fg">{library.name}</span>
            <ScanBadge library={library} />
          </span>
          <span className="text-body-sm text-fg-muted">
            {t(`libraries.kinds.${library.kind}`)}
            {" · "}
            {t(`libraries.counts.${library.kind}`, { count: library.item_count })}
          </span>
        </span>
        <ChevronRight aria-hidden="true" className="size-5 shrink-0 text-fg-subtle" />
      </Link>
    </li>
  );
}
