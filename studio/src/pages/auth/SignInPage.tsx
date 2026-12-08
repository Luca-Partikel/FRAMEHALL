import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";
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
import { AuthLayout, FormAlert, FormNotice } from "./AuthLayout";

const endedReasons: Record<string, string> = {
  [SIGNED_OUT]: "You are signed out.",
  refresh_token_reused:
    "For your safety, this session was signed out: its sign-in was used again from somewhere else. Sign in to continue.",
  invalid_refresh_token: "Your session has ended. Sign in again to continue.",
  invalid_token: "Your session has ended. Sign in again to continue.",
};

function signInError(error: unknown): { title: string; description?: string } {
  if (error instanceof ApiProblem) {
    if (error.code === "invalid_credentials") {
      return { title: "The username or password is not correct." };
    }
    if (error.code === "account_disabled") {
      return {
        title: "This account is disabled.",
        description: "Ask an administrator of this server to enable it again.",
      };
    }
  }
  const message = describeError(error);
  return { title: message.title, description: message.description };
}

export function SignInPage() {
  usePageTitle("Sign in");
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
  const notice =
    (location.state as { notice?: string } | null)?.notice ??
    (endedReason ? endedReasons[endedReason] : undefined);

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

  const failure = signIn.error ? signInError(signIn.error) : undefined;
  const signOutFailed = endedReason === SIGN_OUT_FAILED;

  return (
    <AuthLayout title="Welcome back." description="Sign in with your account on this server.">
      <Form onSubmit={submit} className="flex flex-col gap-5">
        {signOutFailed && (
          <FormAlert
            tone="warning"
            title={
              signOutAgain.isError ? "Sign-out still did not finish." : "Sign-out did not finish."
            }
            action={
              <Button
                variant="secondary"
                size="sm"
                isPending={signOutAgain.isPending}
                pendingLabel="Signing out"
                onPress={() => {
                  signOutAgain.mutate();
                }}
              >
                Sign out again
              </Button>
            }
          >
            Studio could not reach the server, so your session may still be active on this device.
            Sign out again before you leave it.
          </FormAlert>
        )}
        {failure ? (
          <FormAlert title={failure.title}>{failure.description}</FormAlert>
        ) : (
          !signOutFailed && notice && <FormNotice>{notice}</FormNotice>
        )}
        <TextField
          label="Username"
          name="username"
          value={username}
          onChange={setUsername}
          autoComplete="username"
          verbatim
          isRequired
          errorMessage="Enter your username."
        />
        <PasswordField
          label="Password"
          name="password"
          value={password}
          onChange={setPassword}
          autoComplete="current-password"
          isRequired
          errorMessage="Enter your password."
        />
        <Button
          type="submit"
          variant="primary"
          size="lg"
          isPending={signIn.isPending}
          pendingLabel="Signing in"
          className="mt-2 w-full"
        >
          Sign in
        </Button>
        <p className="text-body-sm text-fg-muted">
          Forgot your password? An administrator of this server can set a new one for you.
        </p>
      </Form>
    </AuthLayout>
  );
}
