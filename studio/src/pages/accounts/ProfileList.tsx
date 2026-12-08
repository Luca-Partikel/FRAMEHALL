import { type TFunction } from "i18next";
import { Ellipsis, ImagePlus, KeyRound, Pencil, Plus, Trash2, Unlock } from "lucide-react";
import { type SyntheticEvent, useState } from "react";
import { FileTrigger, Form, MenuTrigger } from "react-aria-components";
import { useTranslation } from "react-i18next";

import {
  AVATAR_MAX_BYTES,
  AVATAR_TYPES,
  useCreateProfile,
  useDeleteProfile,
  useManagedProfiles,
  useProfilePicture,
  useProfilePin,
  useUpdateProfile,
} from "../../api/accounts";
import { fieldErrors, type Profile } from "../../api/auth";
import { type Role } from "../../api/permissions";
import { ApiProblem, coreText } from "../../api/problem";
import { useStickyError } from "../../api/use-sticky-error";
import { Avatar } from "../../design-system/Avatar";
import { Badge } from "../../design-system/Badge";
import { Button, IconButton } from "../../design-system/Button";
import { ConfirmDialog, Dialog } from "../../design-system/Dialog";
import { FormAlert } from "../../design-system/FormAlert";
import { Menu, MenuItem, MenuSeparator } from "../../design-system/Menu";
import { PinField } from "../../design-system/PinField";
import { Radio, RadioGroup } from "../../design-system/RadioGroup";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { ErrorState } from "../../design-system/StatePanel";
import { Switch } from "../../design-system/Switch";
import { TextField } from "../../design-system/TextField";
import { toast } from "../../design-system/toast-queue";
import { usePasswordGate } from "./password-gate";
import { PasswordDialog, PasswordStep } from "./PasswordStep";
import { accountProblem } from "./problems";

/** Age limits offered for kids profiles, in years (German FSK steps). */
const AGE_LIMITS = [0, 6, 12, 16] as const;
const PROFILE_NAME_MAX = 50;

export interface ProfileListProps {
  /** Another account's profiles (administrators); the signed-in account's without it. */
  userId?: string;
  /** The role of the account the profiles belong to. */
  ownerRole: Role;
  /** Whether the signed-in session may set kids profiles and age limits. */
  canRestrict: boolean;
}

type Open =
  | { kind: "create" }
  | { kind: "edit" | "picture" | "pin" | "remove-pin" | "delete"; profile: Profile };

/** An account's profiles, with everything that can be changed about them. */
export function ProfileList({ userId, ownerRole, canRestrict }: ProfileListProps) {
  const { t } = useTranslation();
  const profiles = useManagedProfiles(userId);
  const failure = useStickyError(profiles);
  const [open, setOpen] = useState<Open | null>(null);
  const close = () => {
    setOpen(null);
  };
  // Removing a PIN and deleting a profile are confirmed in dialogs that close at once, so
  // the list owns these requests: their answers arrive after the dialog is gone.
  const removePin = useProfilePin();
  const deleteProfile = useDeleteProfile();
  const gate = usePasswordGate();

  const runRemovePin = (profile: Profile, repeated = false) => {
    const name = profile.display_name;
    removePin.mutate(
      { profileId: profile.id, pin: null },
      {
        onSuccess: () => {
          toast.success(t("accounts.pin.removed", { name }));
        },
        onError: (error) => {
          // After the password is confirmed, the request is repeated once.
          if (
            !repeated &&
            gate.asks(error, () => {
              runRemovePin(profile, true);
            })
          ) {
            return;
          }
          const message = accountProblem(error);
          toast.error(message.title, message.description || undefined);
        },
      },
    );
  };

  const runDelete = (profile: Profile) => {
    const name = profile.display_name;
    deleteProfile.mutate(profile.id, {
      onSuccess: () => {
        toast.success(t("accounts.profiles.deleted", { name }));
      },
      onError: (error) => {
        const message = accountProblem(error);
        toast.error(message.title, message.description || undefined);
      },
    });
  };

  if (!profiles.data) {
    if (failure) {
      const message = accountProblem(failure);
      return (
        <ErrorState
          title={message.title}
          description={message.description}
          code={message.code}
          retrying={profiles.isFetching}
          onRetry={() => void profiles.refetch()}
          headingLevel={3}
        />
      );
    }
    return (
      <LoadingRegion label={t("accounts.profiles.loading")} className="flex flex-col gap-4">
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-full" />
      </LoadingRegion>
    );
  }

  const list = profiles.data;
  return (
    <div className="flex flex-col gap-6">
      <ul className="divide-y divide-line border-y border-line">
        {list.map((profile) => (
          <ProfileRow
            key={profile.id}
            profile={profile}
            isOnly={list.length === 1}
            onAction={(kind) => {
              setOpen({ kind, profile });
            }}
          />
        ))}
      </ul>
      {list.length < 20 && (
        <div>
          <Button
            variant="secondary"
            icon={<Plus aria-hidden="true" />}
            onPress={() => {
              setOpen({ kind: "create" });
            }}
          >
            {t("accounts.profiles.add")}
          </Button>
        </div>
      )}

      {(open?.kind === "create" || open?.kind === "edit") && (
        <ProfileFormDialog
          profile={open.kind === "edit" ? open.profile : undefined}
          userId={userId}
          ownerRole={ownerRole}
          canRestrict={canRestrict}
          onClose={close}
        />
      )}
      {open?.kind === "picture" && <PictureDialog profile={open.profile} onClose={close} />}
      {open?.kind === "pin" && <PinDialog profile={open.profile} onClose={close} />}
      {open?.kind === "remove-pin" && (
        <ConfirmDialog
          title={t("accounts.pin.removeTitle", { name: open.profile.display_name })}
          confirmLabel={t("accounts.profiles.removePin")}
          isOpen
          onOpenChange={(isOpen) => {
            if (!isOpen) close();
          }}
          onConfirm={() => {
            runRemovePin(open.profile);
          }}
        >
          {t("accounts.pin.removeText")}
        </ConfirmDialog>
      )}
      {open?.kind === "delete" && (
        <ConfirmDialog
          title={t("accounts.profiles.deleteTitle", { name: open.profile.display_name })}
          confirmLabel={t("accounts.profiles.delete")}
          tone="danger"
          isOpen
          onOpenChange={(isOpen) => {
            if (!isOpen) close();
          }}
          onConfirm={() => {
            runDelete(open.profile);
          }}
        >
          {t("accounts.profiles.deleteText")}
        </ConfirmDialog>
      )}
      <PasswordDialog gate={gate} />
    </div>
  );
}

function ageLimitLabel(t: TFunction, rating: number): string {
  return rating === 0
    ? t("accounts.profiles.allAges")
    : t("accounts.profiles.ageLimit", { age: rating });
}

function ProfileRow({
  profile,
  isOnly,
  onAction,
}: {
  profile: Profile;
  isOnly: boolean;
  onAction: (kind: "edit" | "picture" | "pin" | "remove-pin" | "delete") => void;
}) {
  const { t } = useTranslation();
  const name = profile.display_name;
  const canDelete = !isOnly && !profile.active;
  return (
    <li className="flex items-center gap-4 py-4">
      <Avatar name={name} picture={profile.avatar} size="lg" locked={profile.has_pin} />
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <p className="truncate text-body font-medium text-fg">{name}</p>
        <div className="flex flex-wrap gap-2">
          {profile.active && <Badge tone="accent">{t("profiles.current")}</Badge>}
          {profile.is_child && (
            <Badge tone="info">
              {t("accounts.profiles.kidsWithLimit", {
                limit: ageLimitLabel(t, profile.max_age_rating ?? 0),
              })}
            </Badge>
          )}
          {profile.has_pin && !profile.pin_locked && <Badge>{t("accounts.profiles.pin")}</Badge>}
          {profile.pin_locked && <Badge tone="warning">{t("profiles.locked")}</Badge>}
        </div>
      </div>
      <MenuTrigger>
        <IconButton
          aria-label={t("accounts.profiles.actionsFor", { name })}
          icon={<Ellipsis aria-hidden="true" />}
        />
        <Menu
          placement="bottom end"
          disabledKeys={canDelete ? [] : ["delete"]}
          onAction={(key) => {
            onAction(key as "edit" | "picture" | "pin" | "remove-pin" | "delete");
          }}
        >
          <MenuItem id="edit" icon={<Pencil aria-hidden="true" />}>
            {t("accounts.profiles.edit")}
          </MenuItem>
          <MenuItem id="picture" icon={<ImagePlus aria-hidden="true" />}>
            {t("accounts.profiles.picture")}
          </MenuItem>
          <MenuItem id="pin" icon={<KeyRound aria-hidden="true" />}>
            {profile.has_pin ? t("accounts.profiles.changePin") : t("accounts.profiles.setPin")}
          </MenuItem>
          {(profile.has_pin || profile.pin_locked) && (
            <MenuItem id="remove-pin" icon={<Unlock aria-hidden="true" />}>
              {t("accounts.profiles.removePin")}
            </MenuItem>
          )}
          <MenuSeparator />
          <MenuItem id="delete" tone="danger" icon={<Trash2 aria-hidden="true" />}>
            {t("accounts.profiles.delete")}
          </MenuItem>
        </Menu>
      </MenuTrigger>
    </li>
  );
}

function ProfileFormDialog({
  profile,
  userId,
  ownerRole,
  canRestrict,
  onClose,
}: {
  profile: Profile | undefined;
  userId: string | undefined;
  ownerRole: Role;
  canRestrict: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const create = useCreateProfile(userId);
  const update = useUpdateProfile();
  const save = profile ? update : create;
  const childAccount = ownerRole === "child";
  const [name, setName] = useState(profile?.display_name ?? "");
  const [isChild, setIsChild] = useState(childAccount || (profile?.is_child ?? false));
  const [ageLimit, setAgeLimit] = useState(
    String(profile?.max_age_rating ?? (childAccount ? 0 : 12)),
  );
  const [nameError, setNameError] = useState<string>();
  const limits: number[] = [...AGE_LIMITS];
  const current = profile?.max_age_rating;
  if (current != null && !limits.includes(current)) limits.push(current);

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setNameError(undefined);
    const displayName = name.trim();
    const restriction = canRestrict
      ? { is_child: isChild, max_age_rating: isChild ? Number(ageLimit) : null }
      : {};
    const onError = (error: unknown) => {
      if (!(error instanceof ApiProblem)) return;
      if (error.code === "profile_name_taken") {
        setNameError(t("accounts.errors.profile_name_taken"));
      } else if (error.code === "validation_error") {
        setNameError(coreText(fieldErrors(error).display_name, t("fields.invalid")));
      }
    };
    const onSuccess = (saved: Profile) => {
      toast.success(
        profile
          ? t("accounts.profiles.saved", { name: saved.display_name })
          : t("accounts.profiles.created", { name: saved.display_name }),
      );
      onClose();
    };
    if (profile) {
      const changes = {
        ...(displayName !== profile.display_name && { display_name: displayName }),
        ...(canRestrict &&
          (restriction.is_child !== profile.is_child ||
            restriction.max_age_rating !== profile.max_age_rating) &&
          restriction),
      };
      if (Object.keys(changes).length === 0) {
        onClose();
        return;
      }
      update.mutate({ profileId: profile.id, changes }, { onSuccess, onError });
    } else {
      create.mutate({ display_name: displayName, ...restriction }, { onSuccess, onError });
    }
  };

  const failure =
    save.error &&
    !(
      save.error instanceof ApiProblem &&
      ["profile_name_taken", "validation_error"].includes(save.error.code)
    )
      ? accountProblem(save.error)
      : undefined;

  return (
    <Dialog
      title={
        profile
          ? t("accounts.profiles.editTitle", { name: profile.display_name })
          : t("accounts.profiles.addTitle")
      }
      isOpen
      onOpenChange={(isOpen) => {
        if (!isOpen) onClose();
      }}
    >
      <Form
        onSubmit={submit}
        validationErrors={nameError ? { display_name: nameError } : {}}
        className="flex flex-col gap-6"
      >
        {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
        <TextField
          label={t("accounts.profiles.name")}
          name="display_name"
          value={name}
          onChange={(value) => {
            setName(value);
            setNameError(undefined);
          }}
          isRequired
          maxLength={PROFILE_NAME_MAX}
          autoComplete="off"
          validate={(value) => (value.trim() ? null : t("fields.required"))}
        />
        {canRestrict && (
          <div className="flex flex-col gap-5">
            <div className="flex flex-col gap-1.5">
              <Switch isSelected={isChild} onChange={setIsChild} isDisabled={childAccount}>
                {t("accounts.profiles.kids")}
              </Switch>
              <p className="text-caption text-fg-muted">
                {childAccount
                  ? t("accounts.profiles.kidsChildAccount")
                  : t("accounts.profiles.kidsHelp")}
              </p>
            </div>
            {isChild && (
              <RadioGroup
                label={t("accounts.profiles.ageLimitLabel")}
                value={ageLimit}
                onChange={setAgeLimit}
                isRequired
              >
                {limits.map((limit) => (
                  <Radio key={limit} value={String(limit)}>
                    {ageLimitLabel(t, limit)}
                  </Radio>
                ))}
              </RadioGroup>
            )}
          </div>
        )}
        <div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
          <Button variant="secondary" onPress={onClose} isDisabled={save.isPending}>
            {t("common.cancel")}
          </Button>
          <Button
            type="submit"
            variant="primary"
            isPending={save.isPending}
            pendingLabel={t("settings.saving")}
          >
            {profile ? t("accounts.profiles.save") : t("accounts.profiles.addSubmit")}
          </Button>
        </div>
      </Form>
    </Dialog>
  );
}

function PictureDialog({ profile, onClose }: { profile: Profile; onClose: () => void }) {
  const { t } = useTranslation();
  const picture = useProfilePicture();
  const [problem, setProblem] = useState<string>();
  const name = profile.display_name;
  // The list refreshes after a change; this dialog keeps showing the newest answer.
  const [shown, setShown] = useState(profile.avatar);

  const upload = (file: File) => {
    setProblem(undefined);
    if (!(AVATAR_TYPES as readonly string[]).includes(file.type)) {
      setProblem(t("accounts.errors.avatar_type_unsupported"));
      return;
    }
    if (file.size > AVATAR_MAX_BYTES) {
      setProblem(t("accounts.errors.avatar_too_large"));
      return;
    }
    picture.mutate(
      { profileId: profile.id, file },
      {
        onSuccess: (saved) => {
          setShown(saved?.avatar ?? null);
          toast.success(t("accounts.picture.saved", { name }));
        },
        onError: (error) => {
          setProblem(accountProblem(error).title);
        },
      },
    );
  };

  const remove = () => {
    setProblem(undefined);
    picture.mutate(
      { profileId: profile.id, file: null },
      {
        onSuccess: () => {
          setShown(null);
          toast.success(t("accounts.picture.removed", { name }));
        },
        onError: (error) => {
          setProblem(accountProblem(error).title);
        },
      },
    );
  };

  return (
    <Dialog
      title={t("accounts.picture.title", { name })}
      description={t("accounts.picture.text")}
      size="sm"
      isOpen
      onOpenChange={(isOpen) => {
        if (!isOpen) onClose();
      }}
      footer={
        <Button variant="secondary" onPress={onClose}>
          {t("common.close")}
        </Button>
      }
    >
      <div className="flex flex-col items-center gap-6 pt-2">
        <Avatar name={name} picture={shown} size="xl" />
        {problem && <FormAlert title={problem}>{t("accounts.picture.rules")}</FormAlert>}
        <div className="flex w-full flex-col gap-3 sm:flex-row sm:justify-center">
          <FileTrigger
            acceptedFileTypes={[...AVATAR_TYPES]}
            onSelect={(files) => {
              const file = files?.[0];
              if (file) upload(file);
            }}
          >
            <Button
              variant="primary"
              icon={<ImagePlus aria-hidden="true" />}
              isPending={picture.isPending}
              pendingLabel={t("accounts.picture.working")}
            >
              {shown ? t("accounts.picture.change") : t("accounts.picture.choose")}
            </Button>
          </FileTrigger>
          {shown && (
            <Button variant="secondary" onPress={remove} isDisabled={picture.isPending}>
              {t("accounts.picture.remove")}
            </Button>
          )}
        </div>
      </div>
    </Dialog>
  );
}

function PinDialog({ profile, onClose }: { profile: Profile; onClose: () => void }) {
  const { t } = useTranslation();
  const setPin = useProfilePin();
  const gate = usePasswordGate();
  const [pin, setPinValue] = useState("");
  const [pinError, setPinError] = useState<string>();
  const name = profile.display_name;

  // After the password is confirmed, the request is repeated once.
  const submit = (value: string, repeated = false) => {
    setPinError(undefined);
    setPin.mutate(
      { profileId: profile.id, pin: value },
      {
        onSuccess: () => {
          toast.success(t("accounts.pin.saved", { name }));
          onClose();
        },
        onError: (error) => {
          if (
            !repeated &&
            gate.asks(error, () => {
              submit(value, true);
            })
          ) {
            return;
          }
          setPinValue("");
          setPinError(accountProblem(error).title);
        },
      },
    );
  };

  return (
    <Dialog
      title={gate.needed ? t("accounts.password.title") : t("accounts.pin.title", { name })}
      size="sm"
      isOpen
      onOpenChange={(isOpen) => {
        if (!isOpen) onClose();
      }}
    >
      {gate.needed ? (
        <PasswordStep onConfirmed={gate.confirmed} onCancel={onClose} />
      ) : (
        <div className="flex flex-col gap-4">
          <p>{t("accounts.pin.text")}</p>
          <PinField
            label={t("accounts.pin.label")}
            name="pin"
            value={pin}
            onChange={(value) => {
              setPinValue(value);
              setPinError(undefined);
            }}
            onComplete={(value) => {
              submit(value);
            }}
            isPending={setPin.isPending}
            pendingLabel={t("accounts.pin.saving")}
            isReadOnly={setPin.isPending}
            isInvalid={pinError !== undefined}
            errorMessage={pinError}
            // eslint-disable-next-line jsx-a11y-x/no-autofocus -- the dialog exists only for this entry
            autoFocus
          />
        </div>
      )}
    </Dialog>
  );
}
