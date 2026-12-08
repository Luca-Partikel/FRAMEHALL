import { type SyntheticEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { Form } from "react-aria-components";

import { fieldErrors } from "../../api/auth";
import { ApiProblem, coreText, describeError } from "../../api/problem";
import {
  normalServerName,
  ROLES,
  SERVER_NAME_MAX,
  type ServerSettings,
  settingsChanges,
  useChangeSettings,
  useServerSettings,
} from "../../api/settings";
import { useStickyError } from "../../api/use-sticky-error";
import { usePageTitle } from "../../app/use-page-title";
import { Button } from "../../design-system/Button";
import { Checkbox, CheckboxGroup } from "../../design-system/Checkbox";
import { FormAlert } from "../../design-system/FormAlert";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { ErrorState } from "../../design-system/StatePanel";
import { TextField } from "../../design-system/TextField";
import { toast } from "../../design-system/toast-queue";
import { PageHeader } from "../PageHeader";

/** Server settings (WP-B7) for administrators: the server's name and who may download. */
export function SettingsPage() {
  const { t } = useTranslation();
  usePageTitle(t("settings.pageTitle"));
  const settings = useServerSettings();
  const failure = useStickyError(settings);
  // Owned here, not by the form: a save starts the form again from the new version, and the
  // save's own callbacks must still run.
  const change = useChangeSettings();
  const [conflict, setConflict] = useState(false);

  return (
    <>
      <PageHeader title={t("settings.title")} description={<p>{t("settings.description")}</p>} />
      <section aria-labelledby="server-settings-heading" className="max-w-2xl">
        <h2 id="server-settings-heading" className="text-title-3 font-semibold text-fg">
          {t("settings.server")}
        </h2>
        <div className="mt-5 border-t border-line pt-6">
          {settings.data ? (
            <ServerSettingsForm
              // A new version (saved here or elsewhere) starts the form from its values.
              key={settings.data.version}
              settings={settings.data}
              change={change}
              conflict={conflict}
              onConflict={() => {
                setConflict(true);
              }}
              onSaved={() => {
                setConflict(false);
              }}
            />
          ) : failure ? (
            <SettingsError
              error={failure}
              retrying={settings.isFetching}
              onRetry={() => void settings.refetch()}
            />
          ) : (
            <LoadingRegion label={t("settings.loading")} className="flex flex-col gap-8">
              <Skeleton className="h-20 w-full" />
              <Skeleton className="h-40 w-full" />
            </LoadingRegion>
          )}
        </div>
      </section>
    </>
  );
}

function SettingsError({
  error,
  retrying,
  onRetry,
}: {
  error: unknown;
  retrying: boolean;
  onRetry: () => void;
}) {
  const message = describeError(error);
  return (
    <ErrorState
      title={message.title}
      description={message.description}
      code={message.code}
      retrying={retrying}
      onRetry={onRetry}
      headingLevel={3}
    />
  );
}

interface ServerSettingsFormProps {
  settings: ServerSettings;
  change: ReturnType<typeof useChangeSettings>;
  /** The last save failed because someone else changed the settings first. */
  conflict: boolean;
  onConflict: () => void;
  onSaved: () => void;
}

function ServerSettingsForm({
  settings,
  change,
  conflict,
  onConflict,
  onSaved,
}: ServerSettingsFormProps) {
  const { t } = useTranslation();
  const [serverName, setServerName] = useState(settings.settings.server_name);
  const [downloadRoles, setDownloadRoles] = useState<string[]>(settings.settings.download_roles);
  const [nameError, setNameError] = useState<string>();

  const changes = settingsChanges(settings, serverName, downloadRoles);
  const defaultName = settings.defaults.server_name;
  const usesDefaultName = normalServerName(serverName) === defaultName;

  const save = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setNameError(undefined);
    if (!changes) return;
    change.mutate(
      { version: settings.version, settings: changes },
      {
        onSuccess: () => {
          onSaved();
          toast.success(t("settings.saved"));
        },
        onError: (error) => {
          if (!(error instanceof ApiProblem)) return;
          if (error.code === "settings_version_conflict") {
            onConflict();
            return;
          }
          if (error.code === "validation_error") {
            const message = fieldErrors(error)["settings.server_name"];
            setNameError(coreText(message, t("fields.invalid")));
          }
        },
      },
    );
  };

  const failure =
    change.error &&
    !(
      change.error instanceof ApiProblem &&
      ["settings_version_conflict", "validation_error"].includes(change.error.code)
    )
      ? describeError(change.error)
      : undefined;

  return (
    <Form
      onSubmit={save}
      validationErrors={nameError ? { server_name: nameError } : {}}
      className="flex flex-col gap-8"
    >
      {conflict && (
        <FormAlert tone="warning" title={t("settings.conflictTitle")}>
          {t("settings.conflictText")}
        </FormAlert>
      )}
      {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}

      <div className="flex flex-col gap-3">
        <TextField
          label={t("settings.serverName")}
          name="server_name"
          value={serverName}
          onChange={(value) => {
            setServerName(value);
            setNameError(undefined);
          }}
          isRequired
          maxLength={SERVER_NAME_MAX}
          autoComplete="off"
          validate={(value) => (normalServerName(value) ? null : t("fields.required"))}
          description={t("settings.serverNameHelp")}
        />
        {!usesDefaultName && (
          <div>
            <Button
              variant="ghost"
              size="sm"
              className="-ml-3"
              onPress={() => {
                setServerName(defaultName);
                setNameError(undefined);
              }}
            >
              {t("settings.useConfiguredName", { name: defaultName })}
            </Button>
          </div>
        )}
      </div>

      <CheckboxGroup
        label={t("settings.downloadRoles")}
        description={t("settings.downloadRolesHelp")}
        name="download_roles"
        value={downloadRoles}
        onChange={setDownloadRoles}
      >
        {ROLES.map((role) => (
          <Checkbox key={role} value={role}>
            {t(`account.roles.${role}`)}
          </Checkbox>
        ))}
      </CheckboxGroup>

      <div className="flex flex-wrap items-center gap-4 border-t border-line pt-6">
        <Button
          type="submit"
          variant="primary"
          isDisabled={!changes}
          isPending={change.isPending}
          pendingLabel={t("settings.saving")}
        >
          {t("settings.save")}
        </Button>
        {!changes && <p className="text-body-sm text-fg-muted">{t("settings.noChanges")}</p>}
      </div>
    </Form>
  );
}
