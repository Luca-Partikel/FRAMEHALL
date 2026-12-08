import { LogOut } from "lucide-react";
import { type SyntheticEvent, useEffect, useRef, useState } from "react";
import { Button as AriaButton, Form } from "react-aria-components";
import { useLocation, useNavigate } from "react-router";

import {
  type Profile,
  useMe,
  useProfiles,
  useReauthenticate,
  useSelectProfile,
  useSignOut,
} from "../../api/auth";
import { ApiProblem, describeError } from "../../api/problem";
import { safeNext } from "../../app/next-path";
import { usePageTitle } from "../../app/use-page-title";
import { Avatar } from "../../design-system/Avatar";
import { Button } from "../../design-system/Button";
import { cx } from "../../design-system/cx";
import { Dialog } from "../../design-system/Dialog";
import { PasswordField } from "../../design-system/PasswordField";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { ErrorState } from "../../design-system/StatePanel";
import { TextField } from "../../design-system/TextField";
import { AuthLayout, FormAlert } from "./AuthLayout";

const PIN = /^[0-9]{4,8}$/;

/** How long to wait after a rate-limited PIN try that came without `Retry-After`. */
const DEFAULT_PIN_WAIT_SECONDS = 60;

const timeFormat = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });

function ProfileTile({
  profile,
  onChoose,
  isDisabled,
}: {
  profile: Profile;
  onChoose: () => void;
  isDisabled: boolean;
}) {
  const state = profile.pin_locked
    ? "Locked"
    : profile.active
      ? "Current profile"
      : profile.has_pin
        ? "PIN protected"
        : undefined;
  return (
    <li>
      <AriaButton
        onPress={onChoose}
        isDisabled={isDisabled}
        className={cx(
          "group flex w-full cursor-default flex-col items-center gap-4 rounded-xl p-4 outline-none",
          "transition-[background-color,scale] duration-(--duration-fast) ease-standard",
          "hover:bg-fill data-disabled:opacity-60 data-pressed:scale-98",
          "data-focus-visible:ring-2 data-focus-visible:ring-focus",
        )}
      >
        <Avatar
          name={profile.display_name}
          size="xl"
          locked={profile.has_pin || profile.pin_locked}
          className={cx(
            "transition-shadow duration-(--duration-fast) ease-standard",
            "group-hover:ring-2 group-hover:ring-fg/60",
            profile.active && "ring-2 ring-accent",
          )}
        />
        <span className="flex flex-col items-center gap-1">
          <span className="max-w-40 truncate text-body-lg font-medium text-fg">
            {profile.display_name}
          </span>
          {state && (
            <span
              className={cx(
                "text-caption",
                profile.pin_locked
                  ? "text-warning"
                  : profile.active
                    ? "text-accent"
                    : "text-fg-muted",
              )}
            >
              {state}
            </span>
          )}
        </span>
      </AriaButton>
    </li>
  );
}

function PinDialog({
  profile,
  onClose,
  onLocked,
  onSelected,
}: {
  profile: Profile | null;
  onClose: () => void;
  onLocked: (profile: Profile) => void;
  onSelected: () => void;
}) {
  const select = useSelectProfile();
  const [pin, setPin] = useState("");
  const [pinError, setPinError] = useState<string>();
  // Core counts tries made while rate limited toward the lock, so Studio does not send
  // any until `Retry-After` has passed. Kept when the dialog closes.
  const [rateLimit, setRateLimit] = useState<{ profileId: string; until: number }>();
  const limited = rateLimit !== undefined && rateLimit.profileId === profile?.id;

  useEffect(() => {
    if (!rateLimit) return;
    const timer = window.setTimeout(
      () => {
        setRateLimit(undefined);
      },
      Math.max(0, rateLimit.until - Date.now()),
    );
    return () => {
      window.clearTimeout(timer);
    };
  }, [rateLimit]);

  const close = () => {
    setPin("");
    setPinError(undefined);
    select.reset();
    onClose();
  };

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!profile || limited) return;
    setPinError(undefined);
    select.mutate(
      { profileId: profile.id, pin },
      {
        onSuccess: () => {
          setPin("");
          onSelected();
        },
        onError: (error) => {
          setPin("");
          if (error instanceof ApiProblem && error.code === "invalid_pin") {
            setPinError("That PIN is not correct. Try again.");
          } else if (error instanceof ApiProblem && error.code === "profile_locked") {
            close();
            onLocked(profile);
          } else if (error instanceof ApiProblem && error.code === "rate_limited") {
            const seconds = error.retryAfterSeconds ?? DEFAULT_PIN_WAIT_SECONDS;
            setRateLimit({ profileId: profile.id, until: Date.now() + seconds * 1000 });
          }
        },
      },
    );
  };

  const failure =
    select.error &&
    !(
      select.error instanceof ApiProblem &&
      ["invalid_pin", "profile_locked", "rate_limited"].includes(select.error.code)
    )
      ? describeError(select.error)
      : undefined;

  return (
    <Dialog
      title={profile ? `Enter the PIN for ${profile.display_name}` : "Enter the PIN"}
      description="This profile is protected with a PIN."
      size="sm"
      isOpen={profile !== null}
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <Form
        onSubmit={submit}
        validationErrors={pinError ? { pin: pinError } : {}}
        className="flex flex-col gap-5"
      >
        {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
        {limited && (
          <FormAlert title="Too many attempts">
            You can try again at {timeFormat.format(rateLimit.until)}. Until then, every try would
            count toward locking {profile.display_name}.
          </FormAlert>
        )}
        <TextField
          label="PIN"
          name="pin"
          type="password"
          inputMode="numeric"
          autoComplete="off"
          maxLength={8}
          value={pin}
          onChange={(value) => {
            setPin(value.replace(/\D/g, ""));
            setPinError(undefined);
          }}
          isRequired
          validate={(value) => (PIN.test(value) ? null : "Enter 4 to 8 digits.")}
          // The dialog exists only to take the PIN: start there.
          // eslint-disable-next-line jsx-a11y-x/no-autofocus
          autoFocus
        />
        <Button
          type="submit"
          variant="primary"
          isPending={select.isPending}
          isDisabled={limited}
          pendingLabel="Checking the PIN"
        >
          Open profile
        </Button>
      </Form>
    </Dialog>
  );
}

function UnlockDialog({
  profile,
  onClose,
  onUnlocked,
}: {
  profile: Profile | null;
  onClose: () => void;
  onUnlocked: (profile: Profile) => void;
}) {
  const reauthenticate = useReauthenticate();
  const [password, setPassword] = useState("");
  const [passwordError, setPasswordError] = useState<string>();

  const close = () => {
    setPassword("");
    setPasswordError(undefined);
    reauthenticate.reset();
    onClose();
  };

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!profile) return;
    reauthenticate.mutate(password, {
      onSuccess: () => {
        close();
        onUnlocked(profile);
      },
      onError: (error) => {
        setPassword("");
        if (error instanceof ApiProblem && error.code === "invalid_current_password") {
          setPasswordError("That password is not correct.");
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
    <Dialog
      title={profile ? `${profile.display_name} is locked` : "Profile locked"}
      description="Too many wrong PINs were entered for this profile. Enter your account password to unlock it."
      size="sm"
      isOpen={profile !== null}
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <Form
        onSubmit={submit}
        validationErrors={passwordError ? { password: passwordError } : {}}
        className="flex flex-col gap-5"
      >
        {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
        <PasswordField
          label="Account password"
          name="password"
          value={password}
          onChange={(value) => {
            setPassword(value);
            setPasswordError(undefined);
          }}
          autoComplete="current-password"
          isRequired
          // The dialog exists only to take the password: start there.
          // eslint-disable-next-line jsx-a11y-x/no-autofocus
          autoFocus
        />
        <Button
          type="submit"
          variant="primary"
          isPending={reauthenticate.isPending}
          pendingLabel="Checking the password"
        >
          Unlock profile
        </Button>
      </Form>
    </Dialog>
  );
}

/**
 * "Who is watching?": the session's active profile decides what content it may see.
 * Profiles can be protected with a PIN; ten wrong PINs lock a profile until the account
 * password is entered again.
 */
export function ProfilePickerPage() {
  usePageTitle("Choose a profile");
  const location = useLocation();
  const navigate = useNavigate();
  const me = useMe();
  const profiles = useProfiles();
  const select = useSelectProfile();
  const signOut = useSignOut();
  const [pinFor, setPinFor] = useState<Profile | null>(null);
  const [unlockFor, setUnlockFor] = useState<Profile | null>(null);
  const autoSelected = useRef(false);

  const next = safeNext(location.search);
  const hasActive = Boolean(me.data?.session.profile_id);
  const finish = () => void navigate(next, { replace: true });

  const choose = (profile: Profile) => {
    if (profile.active) {
      finish();
      return;
    }
    if (profile.pin_locked) {
      setUnlockFor(profile);
      return;
    }
    if (profile.has_pin) {
      setPinFor(profile);
      return;
    }
    select.mutate(
      { profileId: profile.id },
      {
        onSuccess: finish,
        onError: (error) => {
          if (!(error instanceof ApiProblem)) return;
          if (error.code === "pin_required") setPinFor(profile);
          if (error.code === "profile_locked") setUnlockFor(profile);
        },
      },
    );
  };

  // One profile without a PIN: nothing to choose.
  const only = profiles.data?.length === 1 ? profiles.data[0] : undefined;
  const chooseOnly = only && !only.has_pin && !only.pin_locked && !only.active ? only : undefined;
  useEffect(() => {
    if (!chooseOnly || autoSelected.current) return;
    autoSelected.current = true;
    select.mutate({ profileId: chooseOnly.id }, { onSuccess: finish });
  });

  const failure =
    select.error &&
    !(
      select.error instanceof ApiProblem &&
      ["pin_required", "profile_locked"].includes(select.error.code)
    )
      ? describeError(select.error)
      : undefined;

  let content;
  if (profiles.error && !profiles.data) {
    const message = describeError(profiles.error);
    content = (
      <ErrorState
        title={message.title}
        description={message.description}
        code={message.code}
        retrying={profiles.isFetching}
        onRetry={() => void profiles.refetch()}
      />
    );
  } else if (!profiles.data || (chooseOnly && !select.isError)) {
    content = (
      <LoadingRegion label="Loading profiles" className="flex justify-center gap-6">
        {[0, 1, 2].map((key) => (
          <div key={key} className="flex flex-col items-center gap-4 p-4">
            <Skeleton className="size-28 rounded-xl sm:size-32" />
            <Skeleton shape="text" className="w-20" />
          </div>
        ))}
      </LoadingRegion>
    );
  } else {
    content = (
      <ul
        aria-label="Profiles"
        className="mx-auto grid max-w-3xl grid-cols-2 justify-center gap-2 sm:grid-cols-3 md:flex md:flex-wrap"
      >
        {profiles.data.map((profile) => (
          <ProfileTile
            key={profile.id}
            profile={profile}
            isDisabled={select.isPending}
            onChoose={() => {
              choose(profile);
            }}
          />
        ))}
      </ul>
    );
  }

  return (
    <AuthLayout
      eyebrow={me.data ? `Signed in as ${me.data.user.username}` : undefined}
      title="Who is watching?"
      description="Each profile has its own watch history and content settings."
      width="wide"
      card={false}
    >
      {failure && (
        <div className="mx-auto mb-6 max-w-md">
          <FormAlert title={failure.title}>{failure.description}</FormAlert>
        </div>
      )}
      {content}
      <div className="mt-10 flex flex-wrap justify-center gap-3">
        {hasActive && (
          <Button variant="secondary" onPress={finish}>
            Keep the current profile
          </Button>
        )}
        <Button
          variant="ghost"
          icon={<LogOut aria-hidden="true" />}
          isPending={signOut.isPending}
          pendingLabel="Signing out"
          onPress={() => {
            signOut.mutate(undefined, {
              onSettled: () => void navigate("/sign-in", { replace: true }),
            });
          }}
        >
          Sign out
        </Button>
      </div>
      <PinDialog
        profile={pinFor}
        onClose={() => {
          setPinFor(null);
        }}
        onLocked={setUnlockFor}
        onSelected={() => {
          setPinFor(null);
          finish();
        }}
      />
      <UnlockDialog
        profile={unlockFor}
        onClose={() => {
          setUnlockFor(null);
        }}
        onUnlocked={(profile) => {
          if (profile.has_pin) setPinFor({ ...profile, pin_locked: false });
          else choose({ ...profile, pin_locked: false });
        }}
      />
    </AuthLayout>
  );
}
