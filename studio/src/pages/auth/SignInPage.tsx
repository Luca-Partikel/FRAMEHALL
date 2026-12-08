import { useQueryClient } from "@tanstack/react-query";
import { type TFunction } from "i18next";
import { type SyntheticEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { Form } from "react-aria-components";
import { Navigate, useLocation, useNavigate } from "react-router";

import {
  authKeys,
  SIGN_OUT_FAILED,
  SIGNED_OUT,
  useMe,
  useSetupStatus,
  useSignIn,
  useSignOut,
} from "../../api/auth";
import { ApiProblem, describeError } from "../../api/problem";
import { usePageTitle } from "../../app/use-page-title";
import { safeNext } from "../../app/next-path";
import { playStart, prepareStart, startTarget } from "../../brand/start";
import { StartupScreen } from "../../app/StartupScreen";
import { Button } from "../../design-system/Button";
import { PasswordField } from "../../design-system/PasswordField";
import { TextField } from "../../design-system/TextField";
import { FormAlert, FormNotice } from "../../design-system/FormAlert";
import { AuthLayout } from "./AuthLayout";

/** Why the last session ended, by the reason Studio stored, as catalog keys. */
const endedReasons: Partial<Record<string, "signedOut" | "reused" | "expired">> = {
  [SIGNED_OUT]: "signedOut",
  refresh_token_reused: "reused",
  invalid_refresh_token: "expired",
  invalid_token: "expired",
};

function signInError(t: TFunction, error: unknown): { title: string; description?: string } {
  if (error instanceof ApiProblem) {
    if (error.code === "invalid_credentials") {
      return { title: t("signIn.invalidCredentials") };
    }
    if (error.code === "account_disabled") {
      return { title: t("signIn.disabledTitle"), description: t("signIn.disabledText") };
    }
  }
  const message = describeError(error);
  return { title: message.title, description: message.description };
}

export function SignInPage() {
  const { t } = useTranslation();
  usePageTitle(t("signIn.pageTitle"));
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const setup = useSetupStatus();
  const me = useMe();
  const signIn = useSignIn();
  const signOutAgain = useSignOut();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");

  const next = safeNext(location.search);
  const endedReason = queryClient.getQueryData<string>(authKeys.signedOutReason);
  const ended = endedReason ? endedReasons[endedReason] : undefined;
  const notice =
    (location.state as { notice?: string } | null)?.notice ??
    (ended ? t(`signIn.ended.${ended}`) : undefined);

  if (setup.data?.setup_required) return <Navigate to="/setup" replace />;
  if (me.data && !signIn.isPending) return <Navigate to={next} replace />;
  if (setup.isPending) return <StartupScreen />;

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    prepareStart();
    signIn.mutate(
      { username: username.trim(), password },
      {
        onSuccess: (signedIn) => {
          playStart(startTarget(signedIn));
          void navigate(next, { replace: true });
        },
        onError: () => {
          setPassword("");
        },
      },
    );
  };

  const failure = signIn.error ? signInError(t, signIn.error) : undefined;
  const signOutFailed = endedReason === SIGN_OUT_FAILED;

  return (
    <AuthLayout title={t("signIn.title")} description={t("signIn.description")}>
      <Form onSubmit={submit} className="flex flex-col gap-5">
        {signOutFailed && (
          <FormAlert
            tone="warning"
            title={
              signOutAgain.isError
                ? t("signIn.signOutStillUnfinished")
                : t("signIn.signOutUnfinished")
            }
            action={
              <Button
                variant="secondary"
                size="sm"
                isPending={signOutAgain.isPending}
                pendingLabel={t("common.signingOut")}
                onPress={() => {
                  signOutAgain.mutate();
                }}
              >
                {t("signIn.signOutAgain")}
              </Button>
            }
          >
            {t("signIn.signOutUnfinishedText")}
          </FormAlert>
        )}
        {failure ? (
          <FormAlert title={failure.title}>{failure.description}</FormAlert>
        ) : (
          !signOutFailed && notice && <FormNotice>{notice}</FormNotice>
        )}
        <TextField
          label={t("signIn.username")}
          name="username"
          value={username}
          onChange={setUsername}
          autoComplete="username"
          verbatim
          isRequired
          errorMessage={t("signIn.usernameMissing")}
        />
        <PasswordField
          label={t("signIn.password")}
          name="password"
          value={password}
          onChange={setPassword}
          autoComplete="current-password"
          isRequired
          errorMessage={t("signIn.passwordMissing")}
        />
        <Button
          type="submit"
          variant="primary"
          size="lg"
          isPending={signIn.isPending}
          pendingLabel={t("signIn.submitting")}
          className="mt-2 w-full"
        >
          {t("signIn.submit")}
        </Button>
        <p className="text-body-sm text-fg-muted">{t("signIn.forgot")}</p>
      </Form>
    </AuthLayout>
  );
}
