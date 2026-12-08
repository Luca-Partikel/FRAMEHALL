import { type SyntheticEvent, useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import { Form } from "react-aria-components";
import { Navigate, useNavigate } from "react-router";

import { fieldErrors, useSetup, useSetupStatus } from "../../api/auth";
import { ApiProblem, coreText, describeError } from "../../api/problem";
import { StartupScreen } from "../../app/StartupScreen";
import { usePageTitle } from "../../app/use-page-title";
import { playStart, startTarget } from "../../brand/start";
import { Button } from "../../design-system/Button";
import { PasswordField } from "../../design-system/PasswordField";
import { ErrorState } from "../../design-system/StatePanel";
import { TextField } from "../../design-system/TextField";
import { FormAlert } from "../../design-system/FormAlert";
import { AuthLayout } from "./AuthLayout";
import { ServerNameStep } from "./ServerNameStep";

/** Core's rules for usernames and administrator passwords (docs/API.md, password policy). */
const USERNAME = /^[\p{L}\p{N}._-]{3,32}$/u;
const ADMIN_PASSWORD_MIN = 15;
const STEPS = 3;

/**
 * First-run setup (WP-F4): the one-time setup token proves the person runs this server,
 * then they create the first administrator, who is signed in right away and names the
 * server.
 */
export function SetupPage() {
  const { t } = useTranslation();
  usePageTitle(t("setup.pageTitle"));
  const navigate = useNavigate();
  const status = useSetupStatus();
  const setup = useSetup();
  const [step, setStep] = useState<0 | 1 | 2>(0);
  const [token, setToken] = useState("");
  const [tokenError, setTokenError] = useState<string>();
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [serverErrors, setServerErrors] = useState<Record<string, string>>({});

  if (status.isPending) return <StartupScreen />;
  if (status.error && !status.data) {
    const message = describeError(status.error);
    return (
      <AuthLayout title={t("setup.title")}>
        <ErrorState
          title={message.title}
          description={message.description}
          code={message.code}
          retrying={status.isFetching}
          onRetry={() => void status.refetch()}
        />
      </AuthLayout>
    );
  }
  if (!status.data.setup_required && !setup.isSuccess) {
    return <Navigate to="/sign-in" replace state={{ notice: t("setup.alreadySetUp") }} />;
  }

  const continueToAccount = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setTokenError(undefined);
    setStep(1);
  };

  const createAccount = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setServerErrors({});
    setup.mutate(
      { setupToken: token, username: username.trim(), password, displayName },
      {
        onSuccess: () => {
          setStep(2);
        },
        onError: (error) => {
          if (!(error instanceof ApiProblem)) return;
          if (error.code === "invalid_setup_token") {
            setTokenError(t("setup.tokenInvalid"));
            setStep(0);
            return;
          }
          if (error.code === "weak_password") {
            setServerErrors({ password: coreText(error.detail, t("password.weak")) });
            return;
          }
          // Core words field messages in English: other languages get Studio's own sentence.
          const fields = Object.fromEntries(
            Object.entries(fieldErrors(error)).map(([field, message]) => [
              field,
              coreText(message, t("fields.invalid")),
            ]),
          );
          if (fields.setup_token) {
            setTokenError(fields.setup_token);
            setStep(0);
            return;
          }
          setServerErrors(fields);
        },
      },
    );
  };

  const failure =
    setup.error &&
    !(
      setup.error instanceof ApiProblem &&
      ["invalid_setup_token", "weak_password", "validation_error"].includes(setup.error.code)
    )
      ? describeError(setup.error)
      : undefined;

  if (step === 2 && setup.data) {
    const signedIn = setup.data;
    return (
      <ServerNameStep
        context={t("setup.step", { step: 3, total: STEPS })}
        onFinish={() => {
          playStart(startTarget(signedIn));
          void navigate("/", { replace: true });
        }}
      />
    );
  }

  if (step === 0) {
    return (
      <AuthLayout
        context={t("setup.step", { step: 1, total: STEPS })}
        title={t("setup.title")}
        description={t("setup.tokenText")}
      >
        <Form
          onSubmit={continueToAccount}
          validationErrors={tokenError ? { setup_token: tokenError } : {}}
          className="flex flex-col gap-5"
        >
          <TextField
            label={t("setup.token")}
            name="setup_token"
            value={token}
            onChange={(value) => {
              setToken(value);
              setTokenError(undefined);
            }}
            autoComplete="off"
            verbatim
            isRequired
            description={
              <Trans
                i18nKey="setup.tokenHelp"
                components={{ code: <code className="font-mono" /> }}
              />
            }
          />
          <Button type="submit" variant="primary" size="lg" className="mt-2 w-full">
            {t("common.continue")}
          </Button>
        </Form>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      context={t("setup.step", { step: 2, total: STEPS })}
      title={t("setup.adminTitle")}
      description={t("setup.adminText")}
    >
      <Form
        onSubmit={createAccount}
        validationErrors={serverErrors}
        className="flex flex-col gap-5"
      >
        {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
        <TextField
          label={t("setup.username")}
          name="username"
          value={username}
          onChange={setUsername}
          autoComplete="username"
          verbatim
          isRequired
          validate={(value) => (USERNAME.test(value.trim()) ? null : t("setup.usernameRule"))}
          description={t("setup.usernameHelp")}
        />
        <TextField
          label={t("setup.displayName")}
          name="display_name"
          value={displayName}
          onChange={setDisplayName}
          autoComplete="name"
          maxLength={50}
          description={t("setup.displayNameHelp")}
        />
        <PasswordField
          label={t("setup.password")}
          name="password"
          value={password}
          onChange={setPassword}
          autoComplete="new-password"
          isRequired
          validate={(value) =>
            value.length >= ADMIN_PASSWORD_MIN
              ? null
              : t("password.tooShort", { count: ADMIN_PASSWORD_MIN })
          }
          description={t("setup.passwordHelp", { count: ADMIN_PASSWORD_MIN })}
        />
        <PasswordField
          label={t("setup.repeatPassword")}
          name="confirmation"
          value={confirmation}
          onChange={setConfirmation}
          autoComplete="new-password"
          isRequired
          validate={(value) => (value === password ? null : t("password.mismatch"))}
        />
        <div className="mt-2 flex flex-col-reverse gap-3 sm:flex-row">
          <Button
            variant="secondary"
            size="lg"
            onPress={() => {
              setStep(0);
            }}
            isDisabled={setup.isPending}
          >
            {t("common.back")}
          </Button>
          <Button
            type="submit"
            variant="primary"
            size="lg"
            isPending={setup.isPending}
            pendingLabel={t("setup.submitting")}
            className="flex-1"
          >
            {t("setup.submit")}
          </Button>
        </div>
      </Form>
    </AuthLayout>
  );
}
