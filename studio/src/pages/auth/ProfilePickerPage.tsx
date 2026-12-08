import { LogOut } from "lucide-react";
import { type SyntheticEvent, useEffect, useRef, useState } from "react";
import { Form } from "react-aria-components";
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
import { takeHallIntro } from "../../brand/start";
import { Button } from "../../design-system/Button";
import { Dialog } from "../../design-system/Dialog";
import { PasswordField } from "../../design-system/PasswordField";
import { LoadingRegion } from "../../design-system/Skeleton";
import { ErrorState } from "../../design-system/StatePanel";
import { TextField } from "../../design-system/TextField";
import { FormAlert } from "./AuthLayout";
import { type HallProfile, ProfileHall } from "./hall/ProfileHall";

const PIN = /^[0-9]{4,8}$/;

/** How long to wait after a rate-limited PIN try that came without `Retry-After`. */
const DEFAULT_PIN_WAIT_SECONDS = 60;

const timeFormat = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });

function PinDialog({
  profile,
  onClose,
  onLocked,
  onSelected,
}: {
  profile: Profile | null;
  onClose: () => void;
  onLocked: (profile: Profile) => void;
  onSelected: (profile: Profile) => void;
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
          onSelected(profile);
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

function toHallProfile(profile: Profile): HallProfile {
  const state = profile.pin_locked
    ? "locked"
    : profile.active
      ? "current profile"
      : profile.has_pin
        ? "PIN protected"
        : undefined;
  return {
    id: profile.id,
    name: profile.display_name,
    label: state ? `${profile.display_name}, ${state}` : profile.display_name,
    pin: profile.has_pin || profile.pin_locked,
    note: profile.pin_locked
      ? { text: "Locked", tone: "warning" }
      : profile.active
        ? { text: "Current profile", tone: "accent" }
        : undefined,
  };
}

/** Problems that the PIN and unlock dialogs handle themselves. */
const HANDLED_CODES = ["pin_required", "profile_locked"];

function failureOf(error: Error | null) {
  if (!error || (error instanceof ApiProblem && HANDLED_CODES.includes(error.code))) return;
  return describeError(error);
}

/**
 * "Who is watching?": the session's active profile decides what content it may see.
 * Profiles can be protected with a PIN; ten wrong PINs lock a profile until the account
 * password is entered again. Shown as the profile hall: right after a sign-in with the intro
 * on, the intro plays into it; choosing a profile opens its door into Studio.
 */
export function ProfilePickerPage() {
  usePageTitle("Choose a profile");
  const location = useLocation();
  const navigate = useNavigate();
  const me = useMe();
  const profiles = useProfiles();
  const select = useSelectProfile();
  const autoSelect = useSelectProfile();
  const signOut = useSignOut();
  const [intro] = useState(takeHallIntro);
  const [pinFor, setPinFor] = useState<Profile | null>(null);
  const [unlockFor, setUnlockFor] = useState<Profile | null>(null);
  const [opening, setOpening] = useState<{ id: string } | "door" | null>(null);
  const autoSelected = useRef(false);

  const next = safeNext(location.search);
  const hasActive = Boolean(me.data?.session.profile_id);
  const list = profiles.data;
  const finish = () => void navigate(next, { replace: true });
  const open = (profile: Profile) => {
    setOpening({ id: profile.id });
  };

  const choose = (profile: Profile) => {
    if (select.isPending || opening !== null) return;
    if (profile.active) {
      open(profile);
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
        onSuccess: () => {
          open(profile);
        },
        onError: (error) => {
          if (!(error instanceof ApiProblem)) return;
          if (error.code === "pin_required") setPinFor(profile);
          if (error.code === "profile_locked") setUnlockFor(profile);
        },
      },
    );
  };

  // One profile without a PIN: nothing to choose. Its doorway opens by itself.
  const only = list?.length === 1 ? list[0] : undefined;
  const chooseOnly = only && !only.has_pin && !only.pin_locked && !only.active ? only : undefined;
  useEffect(() => {
    if (!chooseOnly || autoSelected.current) return;
    autoSelected.current = true;
    autoSelect.mutate(
      { profileId: chooseOnly.id },
      {
        onSuccess: () => {
          setOpening("door");
        },
      },
    );
  });
  const opensAlone =
    (chooseOnly !== undefined && autoSelect.isIdle) || autoSelect.isPending || autoSelect.isSuccess;

  const failure = failureOf(select.error) ?? failureOf(autoSelect.error);
  const openingIndex =
    opening === null || opening === "door"
      ? opening
      : (list?.findIndex((profile) => profile.id === opening.id) ?? -1);

  let status;
  if (profiles.error && !list) {
    const message = describeError(profiles.error);
    status = {
      delay: false,
      content: (
        <ErrorState
          title={message.title}
          description={message.description}
          code={message.code}
          retrying={profiles.isFetching}
          onRetry={() => void profiles.refetch()}
        />
      ),
    };
  } else if (!list || opensAlone) {
    status = {
      delay: true,
      content: (
        <LoadingRegion label={opensAlone ? "Opening your profile" : "Loading profiles"}>
          <p aria-hidden="true" className="text-body text-fg-muted">
            {opensAlone ? "Opening your profile…" : "Loading profiles…"}
          </p>
        </LoadingRegion>
      ),
    };
  }

  return (
    <>
      <ProfileHall
        profiles={list && !opensAlone ? list.map(toHallProfile) : undefined}
        initialFocus={Math.max(0, list?.findIndex((profile) => profile.active) ?? 0)}
        intro={intro}
        heading="Who is watching?"
        context={me.data ? `Signed in as ${me.data.user.username}` : undefined}
        alert={failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
        status={intro && opensAlone ? undefined : status}
        onChoose={(index) => {
          const profile = list?.[index];
          if (profile) choose(profile);
        }}
        opening={openingIndex}
        onOpened={finish}
        actions={
          <>
            {hasActive && (
              <Button
                variant="secondary"
                onPress={() => {
                  const active = list?.find((profile) => profile.active);
                  if (active) open(active);
                  else finish();
                }}
              >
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
          </>
        }
      />
      <PinDialog
        profile={pinFor}
        onClose={() => {
          setPinFor(null);
        }}
        onLocked={setUnlockFor}
        onSelected={(profile) => {
          setPinFor(null);
          open(profile);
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
    </>
  );
}
