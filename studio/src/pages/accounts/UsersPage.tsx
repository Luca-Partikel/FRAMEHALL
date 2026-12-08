import { ChevronRight, UserPlus } from "lucide-react";
import { type SyntheticEvent, useState } from "react";
import { Form } from "react-aria-components";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { type User, useCreateUser, useUsers } from "../../api/accounts";
import { fieldErrors, useMe } from "../../api/auth";
import { type Role, usePermissions } from "../../api/permissions";
import { ApiProblem, coreText } from "../../api/problem";
import { useStickyError } from "../../api/use-sticky-error";
import { usePageTitle } from "../../app/use-page-title";
import { Avatar } from "../../design-system/Avatar";
import { Badge } from "../../design-system/Badge";
import { Button } from "../../design-system/Button";
import { cx } from "../../design-system/cx";
import { Dialog } from "../../design-system/Dialog";
import { FormAlert } from "../../design-system/FormAlert";
import { PasswordField } from "../../design-system/PasswordField";
import { Radio, RadioGroup } from "../../design-system/RadioGroup";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { ErrorState } from "../../design-system/StatePanel";
import { TextField } from "../../design-system/TextField";
import { toast } from "../../design-system/toast-queue";
import { useFormat } from "../../i18n/format";
import { PageHeader } from "../PageHeader";
import { usePasswordGate } from "./password-gate";
import { PasswordStep } from "./PasswordStep";
import { accountProblem } from "./problems";
import { assignableRoles, passwordMinimum } from "./roles";

/** Core's rule for usernames (docs/API.md). */
const USERNAME = /^[\p{L}\p{N}._-]{3,32}$/u;

/** Every account on the server, and adding one (WP-F5). */
export function UsersPage() {
  const { t } = useTranslation();
  usePageTitle(t("accounts.users.pageTitle"));
  const users = useUsers();
  const failure = useStickyError(users);
  const permissions = usePermissions();
  const me = useMe();
  const [adding, setAdding] = useState(false);
  const role = me.data?.user.role;
  const canAdd = (permissions?.has("users.manage") ?? false) && role !== undefined;

  return (
    <>
      <PageHeader
        title={t("accounts.users.title")}
        description={<p>{t("accounts.users.description")}</p>}
        actions={
          canAdd && (
            <Button
              variant="primary"
              icon={<UserPlus aria-hidden="true" />}
              onPress={() => {
                setAdding(true);
              }}
            >
              {t("accounts.users.add")}
            </Button>
          )
        }
      />
      <div className="max-w-3xl">
        {users.data ? (
          <ul className="divide-y divide-line border-y border-line">
            {users.data.map((user) => (
              <UserRow key={user.id} user={user} isSelf={user.id === me.data?.user.id} />
            ))}
          </ul>
        ) : failure ? (
          <ErrorState
            title={accountProblem(failure).title}
            description={accountProblem(failure).description}
            code={accountProblem(failure).code}
            retrying={users.isFetching}
            onRetry={() => void users.refetch()}
          />
        ) : (
          <LoadingRegion label={t("accounts.users.loading")} className="flex flex-col gap-4">
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
          </LoadingRegion>
        )}
      </div>
      {adding && role && (
        <AddUserDialog
          role={role}
          onClose={() => {
            setAdding(false);
          }}
        />
      )}
    </>
  );
}

function UserRow({ user, isSelf }: { user: User; isSelf: boolean }) {
  const { t } = useTranslation();
  const format = useFormat();
  return (
    <li>
      <Link
        to={`/users/${user.id}`}
        className={cx(
          "group -mx-2 flex items-center gap-4 rounded-md px-2 py-3.5 outline-none",
          "transition-colors duration-(--duration-fast) ease-standard hover:bg-fill focus-visible:ring-2 focus-visible:ring-focus",
        )}
      >
        <Avatar name={user.username} />
        <span className="flex min-w-0 flex-1 flex-col gap-1">
          <span className="flex flex-wrap items-center gap-2">
            <span className="truncate text-body font-medium text-fg">{user.username}</span>
            {isSelf && <Badge tone="accent">{t("accounts.users.you")}</Badge>}
            {user.disabled && <Badge tone="warning">{t("accounts.users.disabled")}</Badge>}
            {user.password_change_required && !user.disabled && (
              <Badge tone="info">{t("accounts.users.temporaryPassword")}</Badge>
            )}
          </span>
          <span className="text-body-sm text-fg-muted">
            {t(`account.roles.${user.role}`)}
            {" · "}
            {user.last_login_at
              ? t("accounts.users.lastSignIn", { time: format.dateTime(user.last_login_at) })
              : t("accounts.users.neverSignedIn")}
          </span>
        </span>
        <ChevronRight aria-hidden="true" className="size-5 shrink-0 text-fg-subtle" />
      </Link>
    </li>
  );
}

function AddUserDialog({ role, onClose }: { role: Role; onClose: () => void }) {
  const { t } = useTranslation();
  const create = useCreateUser();
  const gate = usePasswordGate();
  const roles = assignableRoles(role);
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [newRole, setNewRole] = useState<string>("user");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const minimum = passwordMinimum(newRole as Role);

  const send = (repeated = false) => {
    setErrors({});
    create.mutate(
      {
        username: username.trim(),
        password,
        role: newRole as Role,
        display_name: displayName.trim() || null,
      },
      {
        onSuccess: (user) => {
          setPassword("");
          toast.success(t("accounts.users.created", { username: user.username }));
          onClose();
        },
        onError: (error) => {
          if (
            !repeated &&
            gate.asks(error, () => {
              send(true);
            })
          ) {
            return;
          }
          if (!(error instanceof ApiProblem)) return;
          if (error.code === "username_taken") {
            setErrors({ username: t("accounts.errors.username_taken") });
          } else if (error.code === "weak_password") {
            setErrors({ password: coreText(error.detail, t("password.weak")) });
          } else if (error.code === "validation_error") {
            setErrors(
              Object.fromEntries(
                Object.entries(fieldErrors(error)).map(([field, message]) => [
                  field,
                  coreText(message, t("fields.invalid")),
                ]),
              ),
            );
          }
        },
      },
    );
  };

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    send();
  };

  const failure =
    create.error &&
    !(
      create.error instanceof ApiProblem &&
      ["username_taken", "weak_password", "validation_error", "reauthentication_required"].includes(
        create.error.code,
      )
    )
      ? accountProblem(create.error)
      : undefined;

  return (
    <Dialog
      title={gate.needed ? t("accounts.password.title") : t("accounts.users.addTitle")}
      description={gate.needed ? undefined : t("accounts.users.addText")}
      isOpen
      isDismissable={false}
      onOpenChange={(isOpen) => {
        if (!isOpen) onClose();
      }}
    >
      {gate.needed ? (
        <PasswordStep onConfirmed={gate.confirmed} onCancel={gate.cancel} />
      ) : (
        <Form onSubmit={submit} validationErrors={errors} className="flex flex-col gap-5">
          {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
          <TextField
            label={t("setup.username")}
            name="username"
            value={username}
            onChange={setUsername}
            autoComplete="off"
            verbatim
            isRequired
            validate={(value) => (USERNAME.test(value.trim()) ? null : t("setup.usernameRule"))}
            description={t("accounts.users.usernameHelp")}
          />
          <TextField
            label={t("accounts.users.profileName")}
            name="display_name"
            value={displayName}
            onChange={setDisplayName}
            autoComplete="off"
            maxLength={50}
            description={t("accounts.users.profileNameHelp")}
          />
          <RadioGroup label={t("accounts.users.role")} value={newRole} onChange={setNewRole}>
            {roles.map((option) => (
              <Radio key={option} value={option} description={t(`accounts.roleHelp.${option}`)}>
                {t(`account.roles.${option}`)}
              </Radio>
            ))}
          </RadioGroup>
          <PasswordField
            label={t("accounts.users.temporaryPasswordLabel")}
            name="password"
            value={password}
            onChange={setPassword}
            autoComplete="new-password"
            isRequired
            validate={(value) =>
              value.length >= minimum ? null : t("password.tooShort", { count: minimum })
            }
            description={t("accounts.users.temporaryPasswordHelp", { count: minimum })}
          />
          <div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
            <Button variant="secondary" onPress={onClose} isDisabled={create.isPending}>
              {t("common.cancel")}
            </Button>
            <Button
              type="submit"
              variant="primary"
              isPending={create.isPending}
              pendingLabel={t("accounts.users.creating")}
            >
              {t("accounts.users.addSubmit")}
            </Button>
          </div>
        </Form>
      )}
    </Dialog>
  );
}
