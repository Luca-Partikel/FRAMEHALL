import { ArrowLeft } from "lucide-react";
import { type ReactNode, type SyntheticEvent, useState } from "react";
import { Form } from "react-aria-components";
import { useTranslation } from "react-i18next";
import { useNavigate, useParams } from "react-router";

import { type User, useDeleteUser, useUpdateUser, useUser } from "../../api/accounts";
import { useMe } from "../../api/auth";
import { type Role, usePermissions } from "../../api/permissions";
import { ApiProblem, coreText } from "../../api/problem";
import { useStickyError } from "../../api/use-sticky-error";
import { usePageTitle } from "../../app/use-page-title";
import { Badge } from "../../design-system/Badge";
import { Button, LinkButton } from "../../design-system/Button";
import { ConfirmDialog, Dialog } from "../../design-system/Dialog";
import { FormAlert } from "../../design-system/FormAlert";
import { PasswordField } from "../../design-system/PasswordField";
import { Radio, RadioGroup } from "../../design-system/RadioGroup";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { ErrorState } from "../../design-system/StatePanel";
import { toast } from "../../design-system/toast-queue";
import { PageHeader } from "../PageHeader";
import { usePasswordGate } from "./password-gate";
import { PasswordDialog, PasswordStep } from "./PasswordStep";
import { accountProblem } from "./problems";
import { ProfileList } from "./ProfileList";
import { assignableRoles, canManageRole, passwordMinimum } from "./roles";
import { SessionList } from "./SessionList";

/** One account: its role and state, its profiles and its signed-in devices. */
export function UserPage() {
  const { t } = useTranslation();
  const { userId = "" } = useParams();
  const user = useUser(userId);
  const failure = useStickyError(user);
  usePageTitle(user.data?.username ?? t("accounts.users.pageTitle"));

  return (
    <>
      <div className="mb-6">
        <LinkButton
          href="/users"
          variant="ghost"
          size="sm"
          className="-ml-3"
          icon={<ArrowLeft aria-hidden="true" />}
        >
          {t("accounts.users.back")}
        </LinkButton>
      </div>
      {user.data ? (
        <UserDetails user={user.data} />
      ) : failure ? (
        <>
          <h1 className="sr-only">{t("accounts.users.pageTitle")}</h1>
          <ErrorState
            title={accountProblem(failure).title}
            description={accountProblem(failure).description}
            code={accountProblem(failure).code}
            retrying={user.isFetching}
            onRetry={() => void user.refetch()}
          />
        </>
      ) : (
        <LoadingRegion label={t("accounts.users.loadingOne")} className="flex flex-col gap-6">
          <Skeleton className="h-16 w-64" />
          <Skeleton className="h-40 w-full max-w-3xl" />
        </LoadingRegion>
      )}
    </>
  );
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="max-w-3xl">
      <h2 id={id} className="text-title-3 font-semibold text-fg">
        {title}
      </h2>
      <div className="mt-5">{children}</div>
    </section>
  );
}

function UserDetails({ user }: { user: User }) {
  const { t } = useTranslation();
  const me = useMe();
  const permissions = usePermissions();
  const myRole = me.data?.user.role;
  const isSelf = me.data?.user.id === user.id;
  const canManage = myRole !== undefined && canManageRole(myRole, user.role);

  return (
    <>
      <PageHeader
        title={user.username}
        description={
          <p className="flex flex-wrap items-center gap-2">
            <span>{t(`account.roles.${user.role}`)}</span>
            {isSelf && <Badge tone="accent">{t("accounts.users.you")}</Badge>}
            {user.disabled && <Badge tone="warning">{t("accounts.users.disabled")}</Badge>}
            {user.password_change_required && !user.disabled && (
              <Badge tone="info">{t("accounts.users.temporaryPassword")}</Badge>
            )}
          </p>
        }
      />
      <div className="flex flex-col gap-14">
        <Section id="account-heading" title={t("accounts.user.account")}>
          {canManage ? (
            <AccountControls user={user} myRole={myRole} isSelf={isSelf} />
          ) : (
            <p className="text-body text-fg-muted">{t("accounts.user.ownerOnly")}</p>
          )}
        </Section>
        {canManage && permissions?.has("profiles.restrict") && (
          <Section id="profiles-heading" title={t("accounts.profiles.title")}>
            <ProfileList userId={user.id} ownerRole={user.role} canRestrict />
          </Section>
        )}
        {canManage && permissions?.has("sessions.manage") && (
          <Section id="devices-heading" title={t("accounts.devices.title")}>
            <SessionList userId={user.id} />
          </Section>
        )}
      </div>
    </>
  );
}

function AccountControls({ user, myRole, isSelf }: { user: User; myRole: Role; isSelf: boolean }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const update = useUpdateUser(user.id);
  const remove = useDeleteUser();
  const gate = usePasswordGate();
  const [role, setRole] = useState<string>(user.role);
  const [confirm, setConfirm] = useState<"disable" | "enable" | "delete" | null>(null);
  const [resetting, setResetting] = useState(false);
  const roles = assignableRoles(myRole);
  const options = roles.includes(user.role) ? roles : [user.role, ...roles];
  const name = user.username;

  const report = (error: unknown) => {
    const message = accountProblem(error);
    toast.error(message.title, message.description || undefined);
  };

  const change = (changes: { role?: Role; disabled?: boolean }, done: string, repeated = false) => {
    update.mutate(changes, {
      onSuccess: () => {
        toast.success(done);
      },
      onError: (error) => {
        if (
          !repeated &&
          gate.asks(error, () => {
            change(changes, done, true);
          })
        ) {
          return;
        }
        if (changes.role) setRole(user.role);
        report(error);
      },
    });
  };

  const saveRole = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (role === user.role) return;
    change(
      { role: role as Role },
      t("accounts.user.roleChanged", { username: name, role: t(`account.roles.${role as Role}`) }),
    );
  };

  return (
    <div className="flex flex-col gap-8">
      <Form onSubmit={saveRole} className="flex flex-col gap-4">
        <RadioGroup
          label={t("accounts.users.role")}
          value={role}
          onChange={setRole}
          isDisabled={isSelf}
          description={isSelf ? t("accounts.user.ownRole") : undefined}
        >
          {options.map((option) => (
            <Radio
              key={option}
              value={option}
              isDisabled={!roles.includes(option)}
              description={t(`accounts.roleHelp.${option}`)}
            >
              {t(`account.roles.${option}`)}
            </Radio>
          ))}
        </RadioGroup>
        {!isSelf && (
          <div>
            <Button
              type="submit"
              variant="secondary"
              isDisabled={role === user.role}
              isPending={update.isPending && update.variables.role !== undefined}
              pendingLabel={t("settings.saving")}
            >
              {t("accounts.user.changeRole")}
            </Button>
          </div>
        )}
      </Form>

      {!isSelf && (
        <div className="flex flex-col gap-4 border-t border-line pt-6">
          <ActionRow
            title={t("accounts.user.passwordTitle")}
            text={t("accounts.user.passwordText")}
            action={
              <Button
                variant="secondary"
                onPress={() => {
                  setResetting(true);
                }}
              >
                {t("accounts.user.passwordAction")}
              </Button>
            }
          />
          <ActionRow
            title={user.disabled ? t("accounts.user.enableTitle") : t("accounts.user.disableTitle")}
            text={user.disabled ? t("accounts.user.enableText") : t("accounts.user.disableText")}
            action={
              <Button
                variant="secondary"
                isPending={update.isPending && update.variables.disabled !== undefined}
                pendingLabel={t("settings.saving")}
                onPress={() => {
                  setConfirm(user.disabled ? "enable" : "disable");
                }}
              >
                {user.disabled ? t("accounts.user.enable") : t("accounts.user.disable")}
              </Button>
            }
          />
          <ActionRow
            title={t("accounts.user.deleteTitle")}
            text={t("accounts.user.deleteText")}
            action={
              <Button
                variant="danger"
                isPending={remove.isPending}
                pendingLabel={t("accounts.user.deleting")}
                onPress={() => {
                  setConfirm("delete");
                }}
              >
                {t("accounts.user.delete")}
              </Button>
            }
          />
        </div>
      )}

      <ConfirmDialog
        title={t("accounts.user.disableConfirm", { username: name })}
        confirmLabel={t("accounts.user.disable")}
        tone="danger"
        isOpen={confirm === "disable"}
        onOpenChange={(isOpen) => {
          if (!isOpen) setConfirm(null);
        }}
        onConfirm={() => {
          change({ disabled: true }, t("accounts.user.disabled", { username: name }));
        }}
      >
        {t("accounts.user.disableText")}
      </ConfirmDialog>
      <ConfirmDialog
        title={t("accounts.user.enableConfirm", { username: name })}
        confirmLabel={t("accounts.user.enable")}
        isOpen={confirm === "enable"}
        onOpenChange={(isOpen) => {
          if (!isOpen) setConfirm(null);
        }}
        onConfirm={() => {
          change({ disabled: false }, t("accounts.user.enabled", { username: name }));
        }}
      >
        {t("accounts.user.enableText")}
      </ConfirmDialog>
      <ConfirmDialog
        title={t("accounts.user.deleteConfirm", { username: name })}
        confirmLabel={t("accounts.user.delete")}
        tone="danger"
        isOpen={confirm === "delete"}
        onOpenChange={(isOpen) => {
          if (!isOpen) setConfirm(null);
        }}
        onConfirm={() => {
          remove.mutate(user.id, {
            onSuccess: () => {
              toast.success(t("accounts.user.deleted", { username: name }));
              void navigate("/users", { replace: true });
            },
            onError: report,
          });
        }}
      >
        {t("accounts.user.deleteText")}
      </ConfirmDialog>
      {resetting && (
        <TemporaryPasswordDialog
          user={user}
          onClose={() => {
            setResetting(false);
          }}
        />
      )}
      <PasswordDialog gate={gate} />
    </div>
  );
}

function ActionRow({ title, text, action }: { title: string; text: string; action: ReactNode }) {
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
      <div className="min-w-0">
        <p className="text-body font-medium text-fg">{title}</p>
        <p className="mt-0.5 text-body-sm text-fg-muted">{text}</p>
      </div>
      <div className="shrink-0">{action}</div>
    </div>
  );
}

function TemporaryPasswordDialog({ user, onClose }: { user: User; onClose: () => void }) {
  const { t } = useTranslation();
  const update = useUpdateUser(user.id);
  const gate = usePasswordGate();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string>();
  const minimum = passwordMinimum(user.role);

  const send = (repeated = false) => {
    setError(undefined);
    update.mutate(
      { password },
      {
        onSuccess: () => {
          setPassword("");
          toast.success(t("accounts.user.passwordSet", { username: user.username }));
          onClose();
        },
        onError: (problem) => {
          if (
            !repeated &&
            gate.asks(problem, () => {
              send(true);
            })
          ) {
            return;
          }
          if (problem instanceof ApiProblem && problem.code === "weak_password") {
            setError(coreText(problem.detail, t("password.weak")));
          }
        },
      },
    );
  };

  const failure =
    update.error &&
    !(
      update.error instanceof ApiProblem &&
      ["weak_password", "reauthentication_required"].includes(update.error.code)
    )
      ? accountProblem(update.error)
      : undefined;

  return (
    <Dialog
      title={
        gate.needed
          ? t("accounts.password.title")
          : t("accounts.user.passwordDialog", { username: user.username })
      }
      description={gate.needed ? undefined : t("accounts.user.passwordText")}
      size="sm"
      isOpen
      isDismissable={false}
      onOpenChange={(isOpen) => {
        if (!isOpen) onClose();
      }}
    >
      {gate.needed ? (
        <PasswordStep onConfirmed={gate.confirmed} onCancel={gate.cancel} />
      ) : (
        <Form
          onSubmit={(event) => {
            event.preventDefault();
            send();
          }}
          validationErrors={error ? { password: error } : {}}
          className="flex flex-col gap-5"
        >
          {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
          <PasswordField
            label={t("accounts.users.temporaryPasswordLabel")}
            name="password"
            value={password}
            onChange={(value) => {
              setPassword(value);
              setError(undefined);
            }}
            autoComplete="new-password"
            isRequired
            validate={(value) =>
              value.length >= minimum ? null : t("password.tooShort", { count: minimum })
            }
            description={t("accounts.users.temporaryPasswordHelp", { count: minimum })}
          />
          <div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
            <Button variant="secondary" onPress={onClose} isDisabled={update.isPending}>
              {t("common.cancel")}
            </Button>
            <Button
              type="submit"
              variant="primary"
              isPending={update.isPending}
              pendingLabel={t("settings.saving")}
            >
              {t("accounts.user.passwordSubmit")}
            </Button>
          </div>
        </Form>
      )}
    </Dialog>
  );
}
