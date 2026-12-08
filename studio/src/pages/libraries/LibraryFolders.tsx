import { Folder } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  isScanning,
  type Library,
  type RootProblem,
  useRemoveEmptyRoots,
} from "../../api/libraries";
import { Button } from "../../design-system/Button";
import { ConfirmDialog } from "../../design-system/Dialog";
import { FormAlert } from "../../design-system/FormAlert";
import { toast } from "../../design-system/toast-queue";
import { usePasswordGate } from "../accounts/password-gate";
import { PasswordDialog } from "../accounts/PasswordStep";
import { libraryProblem } from "./problems";

/**
 * A library's folders, with what the last scan found wrong with them. An empty folder keeps
 * its entries (it may be a share that is not mounted) until an administrator removes them.
 */
export function LibraryFolders({ library }: { library: Library }) {
  const { t } = useTranslation();
  const remove = useRemoveEmptyRoots();
  const gate = usePasswordGate();
  const [removing, setRemoving] = useState<RootProblem | null>(null);
  const problems = library.root_problems ?? [];

  const runRemove = (folder: RootProblem, repeated = false) => {
    remove.mutate(
      { libraryId: library.id, roots: [folder.path] },
      {
        onSuccess: () => {
          toast.success(t("libraries.folders.removeStarted", { name: library.name }));
        },
        onError: (error) => {
          if (
            !repeated &&
            gate.asks(error, () => {
              runRemove(folder, true);
            })
          ) {
            return;
          }
          const message = libraryProblem(error);
          toast.error(message.title, message.description || undefined);
        },
      },
    );
  };

  return (
    <>
      <ul className="flex flex-col gap-4">
        {(library.roots ?? []).map((root) => {
          const problem = problems.find((entry) => entry.path === root);
          return (
            <li key={root} className="flex flex-col gap-3">
              <div className="flex items-center gap-3">
                <Folder aria-hidden="true" className="size-4 shrink-0 text-fg-muted" />
                <span className="min-w-0 truncate font-mono text-body-sm text-fg">{root}</span>
              </div>
              {problem && (
                <FormAlert
                  tone="warning"
                  title={t(`libraries.folders.problems.${problem.problem}.title`)}
                  action={
                    problem.problem === "empty" && (
                      <Button
                        variant="secondary"
                        size="sm"
                        aria-label={t("libraries.folders.removeFor", { path: root })}
                        isPending={remove.isPending && remove.variables.roots.includes(root)}
                        // A scan is under way: it may be the one that removes them.
                        isDisabled={isScanning(library)}
                        pendingLabel={t("libraries.folders.removing")}
                        onPress={() => {
                          setRemoving(problem);
                        }}
                      >
                        {t("libraries.folders.remove")}
                      </Button>
                    )
                  }
                >
                  {t(`libraries.folders.problems.${problem.problem}.text`, {
                    count: problem.items,
                  })}
                </FormAlert>
              )}
            </li>
          );
        })}
      </ul>
      <ConfirmDialog
        title={t("libraries.folders.confirmTitle")}
        confirmLabel={t("libraries.folders.remove")}
        tone="danger"
        isOpen={removing !== null}
        onOpenChange={(open) => {
          if (!open) setRemoving(null);
        }}
        onConfirm={() => {
          if (removing) runRemove(removing);
        }}
      >
        <div className="flex flex-col gap-3">
          <p className="font-mono text-body-sm break-all text-fg">{removing?.path}</p>
          <p>{t("libraries.folders.confirmText", { count: removing?.items ?? 0 })}</p>
        </div>
      </ConfirmDialog>
      <PasswordDialog gate={gate} />
    </>
  );
}
