import { LogOut } from "lucide-react";
import { type ReactNode, type SyntheticEvent, useEffect, useId, useRef, useState } from "react";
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
import { PasswordField } from "../../design-system/PasswordField";
import { PIN_LENGTH, PinField } from "../../design-system/PinField";
import { LoadingRegion } from "../../design-system/Skeleton";
import { ErrorState } from "../../design-system/StatePanel";
import { FormAlert } from "./AuthLayout";
import { type HallProfile, ProfileHall } from "./hall/ProfileHall";

const PIN = new RegExp(`^[0-9]{${PIN_LENGTH}}$`);

/** How long to wait after a rate-limited PIN try that came without `Retry-After`. */
const DEFAULT_PIN_WAIT_SECONDS = 60;

const timeFormat = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });

/** Core counts tries made while rate limited toward the lock, so Studio waits them out. */
interface RateLimit {
  profileId: string;
  until: number;
}

/** Title and line above an inline form in the hall. */
function PanelHeading({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <div>
      <h2 id={id} className="text-title-3 font-semibold text-balance text-fg sm:text-title-2">
        {title}
      </h2>
      <p className="mt-1 text-body text-pretty text-fg-muted">{children}</p>
    </div>
  );
}

/**
 * The PIN entry beside a PIN-protected profile, part of the hall. The PIN is checked as
 * soon as its fourth digit is in; Enter only explains a PIN that is too short.
 */
function PinForm({
  profile,
  rateLimit,
  onRateLimited,
  onCancel,
  onLocked,
  onSelected,
}: {
  profile: Profile;
  rateLimit: RateLimit | undefined;
  onRateLimited: (limit: RateLimit) => void;
  onCancel: () => void;
  onLocked: (profile: Profile) => void;
  onSelected: (profile: Profile) => void;
}) {
  const select = useSelectProfile();
  const titleId = useId();
  const [pin, setPin] = useState("");
  const [pinError, setPinError] = useState<string>();
  const limited = rateLimit?.profileId === profile.id;

  const check = (value: string) => {
    if (limited || select.isPending || select.isSuccess || !PIN.test(value)) return;
    setPinError(undefined);
    select.mutate(
      { profileId: profile.id, pin: value },
      {
        onSuccess: () => {
          onSelected(profile);
        },
        onError: (error) => {
          setPin("");
          if (error instanceof ApiProblem && error.code === "invalid_pin") {
            setPinError("That PIN is not correct. Try again.");
          } else if (error instanceof ApiProblem && error.code === "profile_locked") {
            onLocked(profile);
          } else if (error instanceof ApiProblem && error.code === "rate_limited") {
            const seconds = error.retryAfterSeconds ?? DEFAULT_PIN_WAIT_SECONDS;
            onRateLimited({ profileId: profile.id, until: Date.now() + seconds * 1000 });
          }
        },
      },
    );
  };

  const tooShort = `Enter all ${PIN_LENGTH} digits.`;

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    // Browsers stop a short PIN with the field's own validation; this covers the rest.
    if (PIN.test(pin)) check(pin);
    else setPinError(tooShort);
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
    <Form
      aria-labelledby={titleId}
      onSubmit={submit}
      validationErrors={pinError ? { pin: pinError } : {}}
      className="flex flex-col gap-4"
    >
      <PanelHeading id={titleId} title={`Enter the PIN for ${profile.display_name}`}>
        This profile is protected with a <span className="whitespace-nowrap">4-digit</span> PIN.
      </PanelHeading>
      {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
      {limited && (
        <FormAlert title="Too many attempts">
          You can try again at {timeFormat.format(rateLimit.until)}. Until then, every try would
          count toward locking {profile.display_name}.
        </FormAlert>
      )}
      <PinField
        label="PIN"
        name="pin"
        value={pin}
        onChange={(value) => {
          setPin(value);
          setPinError(undefined);
        }}
        onComplete={check}
        isPending={select.isPending}
        pendingLabel="Checking the PIN"
        // Read-only rather than disabled, so focus stays in the entry while it waits.
        isReadOnly={limited || select.isPending || select.isSuccess}
        isRequired
        validate={(value) => (PIN.test(value) ? null : tooShort)}
        // The entry opens because the profile was chosen: typing the PIN is the next step.
        // eslint-disable-next-line jsx-a11y-x/no-autofocus
        autoFocus
      />
      {/* Alone under the slots, so its label lines up with them rather than its padding. */}
      <Button variant="ghost" onPress={onCancel} className="-ml-4 self-start">
        Cancel
      </Button>
    </Form>
  );
}

/** Unlocking a profile locked by wrong PINs, with the account password, beside it. */
function UnlockForm({
  profile,
  onCancel,
  onUnlocked,
}: {
  profile: Profile;
  onCancel: () => void;
  onUnlocked: (profile: Profile) => void;
}) {
  const reauthenticate = useReauthenticate();
  const titleId = useId();
  const [password, setPassword] = useState("");
  const [passwordError, setPasswordError] = useState<string>();

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (reauthenticate.isPending) return;
    reauthenticate.mutate(password, {
      onSuccess: () => {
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
    <Form
      aria-labelledby={titleId}
      onSubmit={submit}
      validationErrors={passwordError ? { password: passwordError } : {}}
      className="flex flex-col gap-4"
    >
      <PanelHeading id={titleId} title={`${profile.display_name} is locked`}>
        Too many wrong PINs were entered for this profile. Enter your account password to unlock it.
      </PanelHeading>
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
        // The entry opens because the locked profile was chosen: the password is the next step.
        // eslint-disable-next-line jsx-a11y-x/no-autofocus
        autoFocus
      />
      <div className="flex flex-wrap gap-2">
        <Button
          type="submit"
          variant="primary"
          isPending={reauthenticate.isPending}
          pendingLabel="Checking the password"
        >
          Unlock profile
        </Button>
        <Button variant="ghost" onPress={onCancel}>
          Cancel
        </Button>
      </div>
    </Form>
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
 * on, the intro plays into it; choosing a profile opens its door into Studio. The PIN (or the
 * account password for a locked profile) is entered beside the chosen profile.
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
  const [panel, setPanel] = useState<{ profile: Profile; mode: "pin" | "unlock" } | null>(null);
  const [rateLimit, setRateLimit] = useState<RateLimit>();
  const [opening, setOpening] = useState<{ id: string } | "door" | null>(null);
  const autoSelected = useRef(false);

  const next = safeNext(location.search);
  const hasActive = Boolean(me.data?.session.profile_id);
  const list = profiles.data;
  const finish = () => void navigate(next, { replace: true });
  const open = (profile: Profile) => {
    setOpening({ id: profile.id });
  };
  const askPin = (profile: Profile) => {
    setPanel({ profile, mode: "pin" });
  };
  const askUnlock = (profile: Profile) => {
    setPanel({ profile: { ...profile, pin_locked: true }, mode: "unlock" });
  };

  // Kept here, not in the PIN entry, so that closing and reopening it does not forget it.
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

  const choose = (profile: Profile) => {
    if (select.isPending || opening !== null) return;
    if (profile.active) {
      setPanel(null);
      open(profile);
      return;
    }
    if (profile.pin_locked) {
      askUnlock(profile);
      return;
    }
    if (profile.has_pin) {
      askPin(profile);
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
          if (error.code === "pin_required") askPin(profile);
          if (error.code === "profile_locked") askUnlock(profile);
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
      panel={
        panel && {
          index: list?.findIndex((profile) => profile.id === panel.profile.id) ?? -1,
          content:
            panel.mode === "pin" ? (
              <PinForm
                key={`pin-${panel.profile.id}`}
                profile={panel.profile}
                rateLimit={rateLimit}
                onRateLimited={setRateLimit}
                onCancel={() => {
                  setPanel(null);
                }}
                onLocked={askUnlock}
                // The entry stays while the door opens; it leaves with the other profiles.
                onSelected={open}
              />
            ) : (
              <UnlockForm
                key={`unlock-${panel.profile.id}`}
                profile={panel.profile}
                onCancel={() => {
                  setPanel(null);
                }}
                onUnlocked={(profile) => {
                  const unlocked = { ...profile, pin_locked: false };
                  if (unlocked.has_pin) {
                    askPin(unlocked);
                  } else {
                    setPanel(null);
                    choose(unlocked);
                  }
                }}
              />
            ),
        }
      }
      onPanelCancel={() => {
        setPanel(null);
      }}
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
  );
}
