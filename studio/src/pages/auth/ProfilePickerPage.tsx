import { type TFunction } from "i18next";
import { LogOut } from "lucide-react";
import { type ReactNode, type SyntheticEvent, useEffect, useId, useRef, useState } from "react";
import { Form } from "react-aria-components";
import { Trans, useTranslation } from "react-i18next";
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
import { FormAlert } from "../../design-system/FormAlert";
import { PasswordField } from "../../design-system/PasswordField";
import { PIN_LENGTH, PinField } from "../../design-system/PinField";
import { LoadingRegion } from "../../design-system/Skeleton";
import { ErrorState } from "../../design-system/StatePanel";
import { useFormat } from "../../i18n/format";
import { type HallProfile, ProfileHall } from "./hall/ProfileHall";

const PIN = new RegExp(`^[0-9]{${PIN_LENGTH}}$`);

/** How long to wait after a rate-limited PIN try that came without `Retry-After`. */
const DEFAULT_PIN_WAIT_SECONDS = 60;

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
  const { t } = useTranslation();
  const format = useFormat();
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
            setPinError(t("profiles.pin.wrong"));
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

  const tooShort = t("profiles.pin.tooShort", { count: PIN_LENGTH });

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
      <PanelHeading id={titleId} title={t("profiles.pin.title", { name: profile.display_name })}>
        <Trans
          i18nKey="profiles.pin.text"
          components={{ nowrap: <span className="whitespace-nowrap" /> }}
        />
      </PanelHeading>
      {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
      {limited && (
        <FormAlert title={t("profiles.pin.limitedTitle")}>
          {t("profiles.pin.limitedText", {
            time: format.time(rateLimit.until),
            name: profile.display_name,
          })}
        </FormAlert>
      )}
      <PinField
        label={t("profiles.pin.label")}
        name="pin"
        value={pin}
        onChange={(value) => {
          setPin(value);
          setPinError(undefined);
        }}
        onComplete={check}
        isPending={select.isPending}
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
        {t("common.cancel")}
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
  const { t } = useTranslation();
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
          setPasswordError(t("profiles.unlock.wrong"));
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
      <PanelHeading id={titleId} title={t("profiles.unlock.title", { name: profile.display_name })}>
        {t("profiles.unlock.text")}
      </PanelHeading>
      {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
      <PasswordField
        label={t("profiles.unlock.password")}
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
          pendingLabel={t("profiles.unlock.submitting")}
        >
          {t("profiles.unlock.submit")}
        </Button>
        <Button variant="ghost" onPress={onCancel}>
          {t("common.cancel")}
        </Button>
      </div>
    </Form>
  );
}

function toHallProfile(t: TFunction, profile: Profile): HallProfile {
  const name = profile.display_name;
  return {
    id: profile.id,
    name,
    label: profile.pin_locked
      ? t("profiles.nameLocked", { name })
      : profile.active
        ? t("profiles.nameCurrent", { name })
        : profile.has_pin
          ? t("profiles.namePin", { name })
          : name,
    pin: profile.has_pin || profile.pin_locked,
    picture: profile.avatar,
    note: profile.pin_locked
      ? { text: t("profiles.locked"), tone: "warning" }
      : profile.active
        ? { text: t("profiles.current"), tone: "accent" }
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
  const { t } = useTranslation();
  usePageTitle(t("profiles.pageTitle"));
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
        <LoadingRegion label={opensAlone ? t("profiles.opening") : t("profiles.loading")}>
          <p aria-hidden="true" className="text-body text-fg-muted">
            {opensAlone ? t("profiles.openingText") : t("profiles.loadingText")}
          </p>
        </LoadingRegion>
      ),
    };
  }

  return (
    <ProfileHall
      profiles={list && !opensAlone ? list.map((profile) => toHallProfile(t, profile)) : undefined}
      initialFocus={Math.max(0, list?.findIndex((profile) => profile.active) ?? 0)}
      intro={intro}
      heading={t("profiles.heading")}
      context={me.data ? t("common.signedInAs", { username: me.data.user.username }) : undefined}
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
              {t("profiles.keepCurrent")}
            </Button>
          )}
          <Button
            variant="ghost"
            icon={<LogOut aria-hidden="true" />}
            isPending={signOut.isPending}
            pendingLabel={t("common.signingOut")}
            onPress={() => {
              signOut.mutate(undefined, {
                onSettled: () => void navigate("/sign-in", { replace: true }),
              });
            }}
          >
            {t("common.signOut")}
          </Button>
        </>
      }
    />
  );
}
