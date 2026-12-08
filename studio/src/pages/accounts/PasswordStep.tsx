import { type SyntheticEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { Form } from "react-aria-components";

import { useReauthenticate } from "../../api/auth";
import { ApiProblem, describeError } from "../../api/problem";
import { Button } from "../../design-system/Button";
import { Dialog } from "../../design-system/Dialog";
import { FormAlert } from "../../design-system/FormAlert";
import { PasswordField } from "../../design-system/PasswordField";
import { type PasswordGate } from "./password-gate";

export interface PasswordStepProps {
  onConfirmed: () => void;
  onCancel: () => void;
}

/** Asks for the account password again, inside a dialog that needed it. */
export function PasswordStep({ onConfirmed, onCancel }: PasswordStepProps) {
  const { t } = useTranslation();
  const reauthenticate = useReauthenticate();
  const [password, setPassword] = useState("");
  const [wrong, setWrong] = useState(false);

  const confirm = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setWrong(false);
    reauthenticate.mutate(password, {
      onSuccess: () => {
        // The password is not kept once Core has confirmed it.
        setPassword("");
        onConfirmed();
      },
      onError: (error) => {
        if (error instanceof ApiProblem && error.code === "invalid_current_password") {
          setWrong(true);
          setPassword("");
        }
      },
    });
  };

  const failure =
    reauthenticate.error &&
    !(
      reauthenticate.error instanceof ApiProblem &&
      reauthenticate.error.code === "invalid_current_password"
    )
      ? describeError(reauthenticate.error)
      : undefined;

  return (
    <Form
      onSubmit={confirm}
      validationErrors={wrong ? { password: t("accounts.password.wrong") } : {}}
      className="flex flex-col gap-5"
    >
      <p className="text-body text-fg-muted">{t("accounts.password.text")}</p>
      {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
      <PasswordField
        label={t("accounts.password.label")}
        name="password"
        value={password}
        onChange={(value) => {
          setPassword(value);
          setWrong(false);
        }}
        autoComplete="current-password"
        isRequired
        // eslint-disable-next-line jsx-a11y-x/no-autofocus -- the step exists only to take this entry
        autoFocus
      />
      <div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
        <Button variant="secondary" onPress={onCancel} isDisabled={reauthenticate.isPending}>
          {t("common.cancel")}
        </Button>
        <Button
          type="submit"
          variant="primary"
          isPending={reauthenticate.isPending}
          pendingLabel={t("accounts.password.checking")}
        >
          {t("accounts.password.confirm")}
        </Button>
      </div>
    </Form>
  );
}

/** The password step on its own, for changes made without a dialog of their own. */
export function PasswordDialog({ gate }: { gate: PasswordGate }) {
  const { t } = useTranslation();
  return (
    <Dialog
      title={t("accounts.password.title")}
      size="sm"
      isOpen={gate.needed}
      onOpenChange={(open) => {
        if (!open) gate.cancel();
      }}
    >
      <PasswordStep onConfirmed={gate.confirmed} onCancel={gate.cancel} />
    </Dialog>
  );
}
