import { type SyntheticEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { Form } from "react-aria-components";

import { fieldErrors } from "../../api/auth";
import { ApiProblem, coreText, describeError } from "../../api/problem";
import {
  normalServerName,
  SERVER_NAME_MAX,
  useChangeSettings,
  useServerSettings,
} from "../../api/settings";
import { prepareStart } from "../../brand/start";
import { Button } from "../../design-system/Button";
import { TextField } from "../../design-system/TextField";
import { FormAlert } from "../../design-system/FormAlert";
import { AuthLayout } from "./AuthLayout";

export interface ServerNameStepProps {
  context: string;
  /** Called once the name is saved, or when the person goes on without saving it. */
  onFinish: () => void;
}

/**
 * The last step of first-run setup: the new administrator is signed in and names the
 * server. The field starts with the name from the server's configuration.
 */
export function ServerNameStep({ context, onFinish }: ServerNameStepProps) {
  const { t } = useTranslation();
  const settings = useServerSettings();
  const change = useChangeSettings();
  const [edited, setEdited] = useState<string>();
  const [nameError, setNameError] = useState<string>();
  const loaded = settings.data;
  const name = edited ?? loaded?.settings.server_name ?? "";

  const finish = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    // Inside the submit gesture, so the start sound may play once setup is done.
    prepareStart();
    setNameError(undefined);
    const next = normalServerName(name);
    if (!loaded || next === loaded.settings.server_name) {
      onFinish();
      return;
    }
    change.mutate(
      { version: loaded.version, settings: { server_name: next } },
      {
        onSuccess: onFinish,
        onError: (error) => {
          if (!(error instanceof ApiProblem) || error.code !== "validation_error") return;
          const message = fieldErrors(error)["settings.server_name"];
          setNameError(coreText(message, t("fields.invalid")));
        },
      },
    );
  };

  const saveFailed =
    change.error &&
    !(change.error instanceof ApiProblem && change.error.code === "validation_error")
      ? describeError(change.error)
      : undefined;
  const loadFailed = !loaded && settings.error ? describeError(settings.error) : undefined;

  return (
    <AuthLayout
      context={context}
      title={t("setup.serverNameTitle")}
      description={t("setup.serverNameText")}
    >
      <Form
        onSubmit={finish}
        validationErrors={nameError ? { server_name: nameError } : {}}
        className="flex flex-col gap-5"
      >
        {loadFailed && (
          <FormAlert
            title={t("setup.serverNameLoadFailed")}
            action={
              <Button
                variant="secondary"
                size="sm"
                isPending={settings.isFetching}
                pendingLabel={t("common.tryingAgain")}
                onPress={() => void settings.refetch()}
              >
                {t("common.tryAgain")}
              </Button>
            }
          >
            {loadFailed.description} {t("setup.serverNameLater")}
          </FormAlert>
        )}
        {saveFailed && (
          <FormAlert
            title={t("setup.serverNameNotSaved")}
            action={
              <Button variant="secondary" size="sm" onPress={onFinish}>
                {t("setup.finishWithoutName")}
              </Button>
            }
          >
            {saveFailed.description} {t("setup.serverNameLater")}
          </FormAlert>
        )}
        <TextField
          label={t("setup.serverName")}
          name="server_name"
          value={name}
          onChange={(value) => {
            setEdited(value);
            setNameError(undefined);
          }}
          isDisabled={!loaded}
          isRequired
          maxLength={SERVER_NAME_MAX}
          autoComplete="off"
          validate={(value) => (normalServerName(value) ? null : t("fields.required"))}
          description={t("setup.serverNameHelp")}
        />
        <Button
          type="submit"
          variant="primary"
          size="lg"
          isPending={change.isPending}
          pendingLabel={t("setup.finishing")}
          className="mt-2 w-full"
        >
          {t("setup.finish")}
        </Button>
      </Form>
    </AuthLayout>
  );
}
