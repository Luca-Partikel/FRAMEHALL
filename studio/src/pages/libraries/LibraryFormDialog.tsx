import { FolderPlus, X } from "lucide-react";
import { type SyntheticEvent, useMemo, useState } from "react";
import { Form } from "react-aria-components";
import { useTranslation } from "react-i18next";

import {
  LIBRARY_KINDS,
  LIBRARY_LANGUAGES,
  LIBRARY_NAME_MAX,
  LIBRARY_ROOTS_MAX,
  type Library,
  type LibraryKind,
  useCreateLibrary,
  useLibraries,
  useUpdateLibrary,
} from "../../api/libraries";
import { ApiProblem } from "../../api/problem";
import { Button, IconButton } from "../../design-system/Button";
import { ConfirmDialog, Dialog } from "../../design-system/Dialog";
import { FormAlert } from "../../design-system/FormAlert";
import { Radio, RadioGroup } from "../../design-system/RadioGroup";
import { Select, SelectItem } from "../../design-system/Select";
import { TextField } from "../../design-system/TextField";
import { toast } from "../../design-system/toast-queue";
import { useFormat } from "../../i18n/format";
import { usePasswordGate } from "../accounts/password-gate";
import { PasswordStep } from "../accounts/PasswordStep";
import { FolderPicker } from "./FolderPicker";
import { libraryProblem } from "./problems";

const DEFAULT_LANGUAGE = "default";

export interface LibraryFormDialogProps {
  /** The library to change; a new one without it. */
  library?: Library;
  onClose: () => void;
  /** Called with the saved library. */
  onSaved?: (library: Library) => void;
}

/** Adds a library, or changes one's name, language and folders. */
export function LibraryFormDialog({ library, onClose, onSaved }: LibraryFormDialogProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const create = useCreateLibrary();
  const update = useUpdateLibrary(library?.id ?? "");
  const save = library ? update : create;
  const libraries = useLibraries();
  const gate = usePasswordGate();

  const [name, setName] = useState(library?.name ?? "");
  const [kind, setKind] = useState<LibraryKind>(library?.kind ?? "movies");
  const [language, setLanguage] = useState(library?.language ?? DEFAULT_LANGUAGE);
  const [roots, setRoots] = useState<string[]>(library?.roots ?? []);
  const [picking, setPicking] = useState(false);
  const [confirmRemoval, setConfirmRemoval] = useState(false);
  const [nameError, setNameError] = useState<string>();
  const [rootsError, setRootsError] = useState<string>();

  // Folders of the other libraries, so the picker can say which library uses one.
  const used = useMemo(() => {
    const map = new Map<string, string>();
    for (const other of libraries.data ?? []) {
      if (other.id === library?.id) continue;
      for (const root of other.roots ?? []) map.set(root, other.name);
    }
    return map;
  }, [libraries.data, library?.id]);

  const languageNames = new Intl.DisplayNames([format.locale], { type: "language" });
  const languageCodes: string[] = [...LIBRARY_LANGUAGES];
  if (library?.language && !languageCodes.includes(library.language)) {
    languageCodes.push(library.language);
  }
  const languages = languageCodes
    .map((code) => ({ code, name: languageNames.of(code) ?? code }))
    .sort((a, b) => a.name.localeCompare(b.name, format.locale));

  const removedRoots = library ? (library.roots ?? []).filter((root) => !roots.includes(root)) : [];

  const send = (repeated = false) => {
    setNameError(undefined);
    setRootsError(undefined);
    const chosenLanguage = language === DEFAULT_LANGUAGE ? null : language;
    const onError = (error: unknown) => {
      if (
        !repeated &&
        gate.asks(error, () => {
          send(true);
        })
      ) {
        return;
      }
      if (!(error instanceof ApiProblem)) return;
      if (error.code === "library_name_taken") setNameError(libraryProblem(error).title);
      if (error.code === "library_root_in_use" || error.code === "invalid_library_root") {
        setRootsError(libraryProblem(error).title);
      }
    };
    const onSuccess = (saved: Library) => {
      toast.success(
        library
          ? t("libraries.form.saved", { name: saved.name })
          : t("libraries.form.created", { name: saved.name }),
      );
      onSaved?.(saved);
      onClose();
    };
    if (library) {
      const sameRoots =
        roots.length === (library.roots ?? []).length &&
        roots.every((root) => library.roots?.includes(root));
      update.mutate(
        {
          ...(name.trim() !== library.name && { name: name.trim() }),
          ...(chosenLanguage !== library.language && { language: chosenLanguage }),
          ...(!sameRoots && { roots }),
        },
        { onSuccess, onError },
      );
    } else {
      create.mutate(
        { name: name.trim(), kind, language: chosenLanguage, roots },
        { onSuccess, onError },
      );
    }
  };

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (roots.length === 0) {
      setRootsError(t("libraries.form.foldersRequired"));
      return;
    }
    if (removedRoots.length > 0) {
      setConfirmRemoval(true);
      return;
    }
    send();
  };

  const failure =
    save.error &&
    !(
      save.error instanceof ApiProblem &&
      [
        "library_name_taken",
        "library_root_in_use",
        "invalid_library_root",
        "reauthentication_required",
      ].includes(save.error.code)
    )
      ? libraryProblem(save.error)
      : undefined;

  return (
    <>
      <Dialog
        title={
          gate.needed
            ? t("accounts.password.title")
            : library
              ? t("libraries.form.editTitle", { name: library.name })
              : t("libraries.form.addTitle")
        }
        isOpen
        onOpenChange={(open) => {
          if (!open) onClose();
        }}
      >
        {gate.needed ? (
          <PasswordStep onConfirmed={gate.confirmed} onCancel={gate.cancel} />
        ) : (
          <Form
            onSubmit={submit}
            validationErrors={nameError ? { name: nameError } : {}}
            className="flex flex-col gap-6"
          >
            {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
            <TextField
              label={t("libraries.form.name")}
              description={t("libraries.form.nameHelp")}
              name="name"
              value={name}
              onChange={(value) => {
                setName(value);
                setNameError(undefined);
              }}
              isRequired
              maxLength={LIBRARY_NAME_MAX}
              autoComplete="off"
              validate={(value) => (value.trim() ? null : t("fields.required"))}
            />
            {!library && (
              <RadioGroup
                label={t("libraries.form.kind")}
                value={kind}
                onChange={(value) => {
                  setKind(value as LibraryKind);
                }}
                isRequired
              >
                {LIBRARY_KINDS.map((option) => (
                  <Radio
                    key={option}
                    value={option}
                    description={t(`libraries.kindHelp.${option}`)}
                  >
                    {t(`libraries.kinds.${option}`)}
                  </Radio>
                ))}
              </RadioGroup>
            )}
            <Select
              label={t("libraries.form.language")}
              description={t("libraries.form.languageHelp")}
              value={language}
              onChange={(key) => {
                setLanguage(String(key));
              }}
            >
              <SelectItem id={DEFAULT_LANGUAGE}>{t("libraries.form.languageDefault")}</SelectItem>
              {languages.map((entry) => (
                <SelectItem key={entry.code} id={entry.code}>
                  {entry.name}
                </SelectItem>
              ))}
            </Select>
            <fieldset className="flex flex-col gap-3">
              <legend className="text-body-sm font-medium text-fg">
                {t("libraries.form.folders")}
              </legend>
              <p className="-mt-1.5 text-caption text-fg-muted">
                {t("libraries.form.foldersHelp")}
              </p>
              {roots.length > 0 && (
                <ul className="flex flex-col gap-2">
                  {roots.map((root) => (
                    <li
                      key={root}
                      className="flex items-center gap-3 rounded-md bg-surface-raised py-1.5 ps-3.5 pe-1.5 ring-1 ring-line ring-inset"
                    >
                      <span className="min-w-0 flex-1 truncate font-mono text-body-sm text-fg">
                        {root}
                      </span>
                      <IconButton
                        aria-label={t("libraries.form.removeFolder", { path: root })}
                        icon={<X aria-hidden="true" />}
                        onPress={() => {
                          setRoots((current) => current.filter((entry) => entry !== root));
                        }}
                      />
                    </li>
                  ))}
                </ul>
              )}
              {rootsError && (
                <p role="alert" className="text-caption font-medium text-danger">
                  {rootsError}
                </p>
              )}
              {roots.length < LIBRARY_ROOTS_MAX && (
                <div>
                  <Button
                    variant="secondary"
                    icon={<FolderPlus aria-hidden="true" />}
                    onPress={() => {
                      setPicking(true);
                    }}
                  >
                    {t("libraries.form.addFolder")}
                  </Button>
                </div>
              )}
            </fieldset>
            <div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
              <Button variant="secondary" onPress={onClose} isDisabled={save.isPending}>
                {t("common.cancel")}
              </Button>
              <Button
                type="submit"
                variant="primary"
                isPending={save.isPending}
                pendingLabel={t("settings.saving")}
              >
                {library ? t("libraries.form.save") : t("libraries.form.addSubmit")}
              </Button>
            </div>
          </Form>
        )}
      </Dialog>
      {picking && (
        <FolderPicker
          used={used}
          chosen={roots}
          onChoose={(path) => {
            setRoots((current) => [...current, path]);
            setRootsError(undefined);
            setPicking(false);
          }}
          onClose={() => {
            setPicking(false);
          }}
        />
      )}
      <ConfirmDialog
        title={t("libraries.form.removeTitle", { count: removedRoots.length })}
        confirmLabel={t("libraries.form.removeConfirm", { count: removedRoots.length })}
        tone="danger"
        isOpen={confirmRemoval}
        onOpenChange={(open) => {
          if (!open) setConfirmRemoval(false);
        }}
        onConfirm={() => {
          send();
        }}
      >
        {t("libraries.form.removeText")}
      </ConfirmDialog>
    </>
  );
}
