import { ArrowUp, ChevronRight, Folder, HardDrive } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useFolders } from "../../api/libraries";
import { useStickyError } from "../../api/use-sticky-error";
import { Badge } from "../../design-system/Badge";
import { Button } from "../../design-system/Button";
import { cx } from "../../design-system/cx";
import { Dialog } from "../../design-system/Dialog";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { EmptyState, ErrorState } from "../../design-system/StatePanel";
import { libraryProblem } from "./problems";

export interface FolderPickerProps {
  /** Folders other libraries use, with their library's name: they can't be chosen again. */
  used: ReadonlyMap<string, string>;
  /** Folders already chosen for this library. */
  chosen: readonly string[];
  onChoose: (path: string) => void;
  onClose: () => void;
}

/** One folder is inside the other, or they are the same (Core refuses such roots). */
function overlaps(first: string, second: string): boolean {
  return first === second || first.startsWith(`${second}/`) || second.startsWith(`${first}/`);
}

/** Browse the server's media folders and pick one. Lists folders only, never files. */
export function FolderPicker({ used, chosen, onChoose, onClose }: FolderPickerProps) {
  const { t } = useTranslation();
  const [path, setPath] = useState<string | null>(null);
  const page = useFolders(path);
  const failure = useStickyError(page);

  const usedBy = (folder: string) => {
    for (const [root, library] of used) if (overlaps(root, folder)) return library;
    return undefined;
  };
  const blockedBy = path === null ? undefined : usedBy(path);
  const alreadyChosen = path !== null && chosen.some((root) => overlaps(root, path));
  const name = path?.split("/").pop() ?? "";

  return (
    <Dialog
      title={t("libraries.picker.title")}
      description={path ?? t("libraries.picker.mediaFolders")}
      isOpen
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      footer={
        <>
          <Button variant="secondary" onPress={onClose}>
            {t("common.cancel")}
          </Button>
          <Button
            variant="primary"
            isDisabled={path === null || blockedBy !== undefined || alreadyChosen}
            onPress={() => {
              if (path !== null) onChoose(path);
            }}
          >
            {path === null
              ? t("libraries.picker.chooseNone")
              : t("libraries.picker.choose", { name })}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {path !== null && (
          <div>
            <Button
              variant="ghost"
              size="sm"
              icon={<ArrowUp aria-hidden="true" />}
              onPress={() => {
                setPath(page.data?.path === path ? (page.data.parent ?? null) : null);
              }}
            >
              {page.data?.parent ? t("libraries.picker.up") : t("libraries.picker.toMediaFolders")}
            </Button>
          </div>
        )}
        {blockedBy !== undefined && (
          <p className="text-body-sm text-warning">
            {t("libraries.picker.inUse", { library: blockedBy })}
          </p>
        )}
        {alreadyChosen && (
          <p className="text-body-sm text-fg-muted">{t("libraries.picker.alreadyChosen")}</p>
        )}
        {page.data ? (
          page.data.folders.length === 0 ? (
            <EmptyState
              headingLevel={3}
              icon={path === null ? <HardDrive /> : <Folder />}
              title={
                path === null ? t("libraries.picker.noMediaFolders") : t("libraries.picker.empty")
              }
              description={
                path === null
                  ? t("libraries.picker.noMediaFoldersText")
                  : t("libraries.picker.emptyText")
              }
            />
          ) : (
            <ul
              aria-label={t("libraries.picker.listLabel")}
              className="divide-y divide-line border-y border-line"
            >
              {page.data.folders.map((folder) => {
                const library = usedBy(folder.path);
                return (
                  <li key={folder.path}>
                    <button
                      type="button"
                      onClick={() => {
                        setPath(folder.path);
                      }}
                      className={cx(
                        "flex min-h-12 w-full items-center gap-3 px-2 py-2.5 text-start outline-none",
                        "rounded-md transition-colors duration-(--duration-fast) ease-standard hover:bg-fill",
                        "focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-inset",
                      )}
                    >
                      {path === null ? (
                        <HardDrive aria-hidden="true" className="size-5 shrink-0 text-fg-muted" />
                      ) : (
                        <Folder aria-hidden="true" className="size-5 shrink-0 text-fg-muted" />
                      )}
                      <span className="min-w-0 flex-1 truncate text-body text-fg">
                        {folder.name}
                      </span>
                      {library !== undefined && <Badge>{library}</Badge>}
                      <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-fg-subtle" />
                    </button>
                  </li>
                );
              })}
            </ul>
          )
        ) : failure ? (
          <ErrorState
            headingLevel={3}
            title={libraryProblem(failure).title}
            description={libraryProblem(failure).description}
            code={libraryProblem(failure).code}
            retrying={page.isFetching}
            onRetry={() => {
              if (path === null) void page.refetch();
              else setPath(null);
            }}
          />
        ) : (
          <LoadingRegion label={t("libraries.picker.loading")} className="flex flex-col gap-2">
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </LoadingRegion>
        )}
        {page.data?.next_cursor && (
          <p className="text-caption text-fg-muted">{t("libraries.picker.more")}</p>
        )}
      </div>
    </Dialog>
  );
}
