import { type SyntheticEvent, useState } from "react";
import { Form } from "react-aria-components";
import { Navigate, useLocation, useNavigate } from "react-router";

import { useChangePassword, useMe, useSignOut } from "../../api/auth";
import { ApiProblem, describeError } from "../../api/problem";
import { safeNext } from "../../app/next-path";
import { usePageTitle } from "../../app/use-page-title";
import { Button } from "../../design-system/Button";
import { PasswordField } from "../../design-system/PasswordField";
import { AuthLayout, FormAlert } from "./AuthLayout";

const FIELD_CODES = new Set(["invalid_current_password", "weak_password"]);

/**
 * Replaces a temporary password (set by an administrator or the recovery command).
 * Until then, Core answers every other request with `password_change_required`.
 */
export function ChangePasswordPage() {
  usePageTitle("Choose a new password");
  const location = useLocation();
  const navigate = useNavigate();
  const me = useMe();
  const change = useChangePassword();
  const signOut = useSignOut();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [serverErrors, setServerErrors] = useState<Record<string, string>>({});

  const destination = safeNext(location.search);
  const user = me.data?.user;
  if (user && !user.password_change_required) return <Navigate to={destination} replace />;

  const minimum = user?.role === "superadmin" || user?.role === "admin" ? 15 : 12;

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setServerErrors({});
    change.mutate(
      { currentPassword: current, newPassword: next },
      {
        onSuccess: () => {
          void navigate(destination, { replace: true });
        },
        onError: (error) => {
          if (!(error instanceof ApiProblem)) return;
          if (error.code === "invalid_current_password") {
            setServerErrors({ current_password: "This is not the current password." });
            setCurrent("");
          } else if (error.code === "weak_password") {
            setServerErrors({ new_password: error.detail ?? "Choose a stronger password." });
          }
        },
      },
    );
  };

  const failure =
    change.error && !(change.error instanceof ApiProblem && FIELD_CODES.has(change.error.code))
      ? describeError(change.error)
      : undefined;

  return (
    <AuthLayout
      context={user ? `Signed in as ${user.username}` : undefined}
      title="Choose your own password."
      description="Someone else set the password of this account. Choose a new one that only you know to continue."
    >
      <Form onSubmit={submit} validationErrors={serverErrors} className="flex flex-col gap-5">
        {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
        <PasswordField
          label="Current password"
          name="current_password"
          value={current}
          onChange={setCurrent}
          autoComplete="current-password"
          isRequired
          description="The temporary password you signed in with."
        />
        <PasswordField
          label="New password"
          name="new_password"
          value={next}
          onChange={setNext}
          autoComplete="new-password"
          isRequired
          validate={(value) => {
            if (value.length < minimum) return `Use at least ${minimum} characters.`;
            if (value === current) return "Choose a password different from the current one.";
            return null;
          }}
          description={`At least ${minimum} characters. A few unrelated words work well.`}
        />
        <PasswordField
          label="Repeat the new password"
          name="confirmation"
          value={confirmation}
          onChange={setConfirmation}
          autoComplete="new-password"
          isRequired
          validate={(value) => (value === next ? null : "The passwords do not match.")}
        />
        <Button
          type="submit"
          variant="primary"
          size="lg"
          isPending={change.isPending}
          pendingLabel="Saving the password"
          className="mt-2 w-full"
        >
          Save and continue
        </Button>
        <Button
          variant="ghost"
          isDisabled={change.isPending}
          isPending={signOut.isPending}
          pendingLabel="Signing out"
          onPress={() => {
            signOut.mutate(undefined, {
              onSettled: () => void navigate("/sign-in", { replace: true }),
            });
          }}
        >
          Sign out instead
        </Button>
      </Form>
    </AuthLayout>
  );
}
