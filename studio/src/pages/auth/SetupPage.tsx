import { type SyntheticEvent, useState } from "react";
import { Form } from "react-aria-components";
import { Navigate, useNavigate } from "react-router";

import { fieldErrors, useSetup, useSetupStatus } from "../../api/auth";
import { ApiProblem, describeError } from "../../api/problem";
import { StartupScreen } from "../../app/StartupScreen";
import { usePageTitle } from "../../app/use-page-title";
import { Button } from "../../design-system/Button";
import { PasswordField } from "../../design-system/PasswordField";
import { ErrorState } from "../../design-system/StatePanel";
import { TextField } from "../../design-system/TextField";
import { AuthLayout, FormAlert } from "./AuthLayout";

/** Core's rules for usernames and administrator passwords (docs/API.md, password policy). */
const USERNAME = /^[\p{L}\p{N}._-]{3,32}$/u;
const ADMIN_PASSWORD_MIN = 15;

const steps = ["Setup token", "Administrator"] as const;

function StepIndicator({ current }: { current: 0 | 1 }) {
  return (
    <ol aria-label="Setup steps" className="mb-6 flex items-center gap-3">
      {steps.map((label, index) => (
        <li
          key={label}
          aria-current={index === current ? "step" : undefined}
          className="flex items-center gap-3"
        >
          {index > 0 && <span aria-hidden="true" className="h-px w-6 bg-line-strong" />}
          <span
            className={
              index === current
                ? "flex items-center gap-2 text-body-sm font-medium text-fg"
                : "flex items-center gap-2 text-body-sm text-fg-subtle"
            }
          >
            <span
              aria-hidden="true"
              className={
                index <= current
                  ? "grid size-6 place-items-center rounded-full bg-accent text-caption font-semibold text-accent-fg"
                  : "grid size-6 place-items-center rounded-full bg-fill text-caption font-semibold text-fg-muted"
              }
            >
              {index + 1}
            </span>
            {label}
          </span>
        </li>
      ))}
    </ol>
  );
}

/**
 * First-run setup (WP-F4): the one-time setup token proves the person runs this server,
 * then they create the first administrator, who is signed in right away.
 */
export function SetupPage() {
  usePageTitle("Set up FRAMEHALL");
  const navigate = useNavigate();
  const status = useSetupStatus();
  const setup = useSetup();
  const [step, setStep] = useState<0 | 1>(0);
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
      <AuthLayout title="Set up your server." card={false}>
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
    return (
      <Navigate
        to="/sign-in"
        replace
        state={{ notice: "This server is already set up. Sign in with your account." }}
      />
    );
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
          void navigate("/", { replace: true });
        },
        onError: (error) => {
          if (!(error instanceof ApiProblem)) return;
          if (error.code === "invalid_setup_token") {
            setTokenError(
              "This setup token is not valid. Copy it again from the server, or create a new one with framehall setup-token.",
            );
            setStep(0);
            return;
          }
          if (error.code === "weak_password") {
            setServerErrors({ password: error.detail ?? "Choose a stronger password." });
            return;
          }
          const fields = fieldErrors(error);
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

  if (step === 0) {
    return (
      <AuthLayout
        eyebrow="First-run setup"
        title="Set up your server."
        description="Your server created a one-time setup token when it started. Entering it proves that you run this server."
      >
        <StepIndicator current={0} />
        <Form
          onSubmit={continueToAccount}
          validationErrors={tokenError ? { setup_token: tokenError } : {}}
          className="flex flex-col gap-5"
        >
          <TextField
            label="Setup token"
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
              <>
                It is in the file <code className="font-mono">setup-token</code> in the
                server&apos;s configuration folder. Running{" "}
                <code className="font-mono">framehall setup-token</code> on the server prints a new
                one.
              </>
            }
          />
          <Button type="submit" variant="primary" size="lg" className="mt-2 w-full">
            Continue
          </Button>
        </Form>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      eyebrow="First-run setup"
      title="Create the administrator."
      description="This account manages the server, its users and its libraries. You can add more accounts later."
    >
      <StepIndicator current={1} />
      <Form
        onSubmit={createAccount}
        validationErrors={serverErrors}
        className="flex flex-col gap-5"
      >
        {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
        <TextField
          label="Username"
          name="username"
          value={username}
          onChange={setUsername}
          autoComplete="username"
          verbatim
          isRequired
          validate={(value) =>
            USERNAME.test(value.trim())
              ? null
              : "Use 3 to 32 letters, digits, dots, hyphens or underscores."
          }
          description="3 to 32 letters, digits, dots, hyphens or underscores. You sign in with it."
        />
        <TextField
          label="Your name"
          name="display_name"
          value={displayName}
          onChange={setDisplayName}
          autoComplete="name"
          maxLength={50}
          description="Shown on your profile. Leave it empty to use the username."
        />
        <PasswordField
          label="Password"
          name="password"
          value={password}
          onChange={setPassword}
          autoComplete="new-password"
          isRequired
          validate={(value) =>
            value.length >= ADMIN_PASSWORD_MIN
              ? null
              : `Use at least ${ADMIN_PASSWORD_MIN} characters.`
          }
          description="At least 15 characters. A few unrelated words work well. Avoid common passwords, your username and the server's name."
        />
        <PasswordField
          label="Repeat the password"
          name="confirmation"
          value={confirmation}
          onChange={setConfirmation}
          autoComplete="new-password"
          isRequired
          validate={(value) => (value === password ? null : "The passwords do not match.")}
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
            Back
          </Button>
          <Button
            type="submit"
            variant="primary"
            size="lg"
            isPending={setup.isPending}
            pendingLabel="Creating the account"
            className="flex-1"
          >
            Create account and sign in
          </Button>
        </div>
      </Form>
    </AuthLayout>
  );
}
