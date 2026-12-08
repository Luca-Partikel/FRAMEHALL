import { type SyntheticEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { Form } from "react-aria-components";
import { Navigate, useLocation, useNavigate } from "react-router";

import { useChangePassword, useMe, useSignOut } from "../../api/auth";
import { ApiProblem, coreText, describeError } from "../../api/problem";
import { safeNext } from "../../app/next-path";
import { usePageTitle } from "../../app/use-page-title";
import { Button } from "../../design-system/Button";
import { PasswordField } from "../../design-system/PasswordField";
import { FormAlert } from "../../design-system/FormAlert";
import { AuthLayout } from "./AuthLayout";

const FIELD_CODES = new Set(["invalid_current_password", "weak_password"]);

/**
 * Replaces a temporary password (set by an administrator or the recovery command).
 * Until then, Core answers every other request with `password_change_required`.
 */
export function ChangePasswordPage() {
  const { t } = useTranslation();
  usePageTitle(t("changePassword.pageTitle"));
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
            setServerErrors({ current_password: t("changePassword.notCurrent") });
            setCurrent("");
          } else if (error.code === "weak_password") {
            setServerErrors({ new_password: coreText(error.detail, t("password.weak")) });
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
      context={user ? t("common.signedInAs", { username: user.username }) : undefined}
      title={t("changePassword.title")}
      description={t("changePassword.description")}
    >
      <Form onSubmit={submit} validationErrors={serverErrors} className="flex flex-col gap-5">
        {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
        <PasswordField
          label={t("changePassword.current")}
          name="current_password"
          value={current}
          onChange={setCurrent}
          autoComplete="current-password"
          isRequired
          description={t("changePassword.currentHelp")}
        />
        <PasswordField
          label={t("changePassword.new")}
          name="new_password"
          value={next}
          onChange={setNext}
          autoComplete="new-password"
          isRequired
          validate={(value) => {
            if (value.length < minimum) return t("password.tooShort", { count: minimum });
            if (value === current) return t("changePassword.sameAsCurrent");
            return null;
          }}
          description={t("changePassword.newHelp", { count: minimum })}
        />
        <PasswordField
          label={t("changePassword.repeat")}
          name="confirmation"
          value={confirmation}
          onChange={setConfirmation}
          autoComplete="new-password"
          isRequired
          validate={(value) => (value === next ? null : t("password.mismatch"))}
        />
        <Button
          type="submit"
          variant="primary"
          size="lg"
          isPending={change.isPending}
          pendingLabel={t("changePassword.submitting")}
          className="mt-2 w-full"
        >
          {t("changePassword.submit")}
        </Button>
        <Button
          variant="ghost"
          isDisabled={change.isPending}
          isPending={signOut.isPending}
          pendingLabel={t("common.signingOut")}
          onPress={() => {
            signOut.mutate(undefined, {
              onSettled: () => void navigate("/sign-in", { replace: true }),
            });
          }}
        >
          {t("changePassword.signOutInstead")}
        </Button>
      </Form>
    </AuthLayout>
  );
}
