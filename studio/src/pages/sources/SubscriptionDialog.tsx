import { type SyntheticEvent, useState } from "react";
import { Form } from "react-aria-components";
import { useTranslation } from "react-i18next";

import { ApiProblem } from "../../api/problem";
import {
  type ImportMode,
  type NewSubscription,
  type Provider,
  RIGHTS_BASES,
  type RightsBasis,
  SEARCH_TEXT_MAX,
  type Subscription,
  type SubscriptionChanges,
  URL_MAX,
  useCreateSubscription,
  useDestinations,
  useUpdateSubscription,
} from "../../api/sources";
import { Button, LinkButton } from "../../design-system/Button";
import { Dialog } from "../../design-system/Dialog";
import { FormAlert } from "../../design-system/FormAlert";
import { Radio, RadioGroup } from "../../design-system/RadioGroup";
import { Select, SelectItem } from "../../design-system/Select";
import { Skeleton } from "../../design-system/Skeleton";
import { TextField } from "../../design-system/TextField";
import { toast } from "../../design-system/toast-queue";
import { useFormat } from "../../i18n/format";
import { destinationName, requestedDestination } from "./destinations";
import { sourceProblem } from "./problems";
import {
  followable,
  INTERVALS,
  isInterval,
  kindsOf,
  needsRightsBasis,
  SUBSCRIPTION_NAME_MAX,
  useIntervalText,
} from "./subscription-rules";

type Kind = Subscription["kind"];

const IMPORT_MODES: readonly ImportMode[] = ["future", "new", "all", "selected"];
const SINCE = { week: 7, month: 30, quarter: 91, year: 365 } as const;
type Since = keyof typeof SINCE | "keep";

/** The calendar day `days` before today, as Core expects it (YYYY-MM-DD). */
function daysAgo(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() - days);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${String(date.getFullYear())}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

const URL_CODES = [
  "url_rejected",
  "no_provider_for_url",
  "url_of_another_provider",
  "wrong_kind_of_url",
];

export interface SubscriptionDialogProps {
  providers: readonly Provider[];
  /** The subscription to change; a new one without it. */
  subscription?: Subscription;
  onClose: () => void;
  onSaved?: (subscription: Subscription) => void;
}

/** Follows a playlist, a channel or a saved search; or changes how one is followed. */
export function SubscriptionDialog({
  providers,
  subscription,
  onClose,
  onSaved,
}: SubscriptionDialogProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const intervalText = useIntervalText();
  const destinations = useDestinations();
  const create = useCreateSubscription();
  const update = useUpdateSubscription(subscription?.id ?? "");
  const save = subscription ? update : create;
  const candidates = followable(providers);

  const [providerId, setProviderId] = useState<string | null>(subscription?.provider_id ?? null);
  const provider =
    providers.find((p) => p.id === providerId) ?? (subscription ? undefined : candidates[0]);
  const kinds: Kind[] = provider ? kindsOf(provider) : [];
  const [kindChoice, setKindChoice] = useState<Kind | null>(subscription?.kind ?? null);
  const kind = kindChoice && kinds.includes(kindChoice) ? kindChoice : kinds[0];
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [channel, setChannel] = useState("");
  const [name, setName] = useState(subscription?.name ?? "");
  const [mode, setMode] = useState<ImportMode>(subscription?.import_mode ?? "future");
  const [since, setSince] = useState<Since>(subscription?.since ? "keep" : "month");
  const [interval, setInterval] = useState(subscription?.interval_minutes ?? 360);
  const [destination, setDestination] = useState<string | null>(null);
  const [rights, setRights] = useState<RightsBasis | null>(subscription?.rights_basis ?? null);
  const [urlError, setUrlError] = useState<string>();

  const usable = (destinations.data ?? []).filter((d) => d.usable);
  const preferred = usable.find((d) => d.kind === "library") ?? usable[0];
  // A subscription without a destination saves to the downloads folder.
  const downloadsFolder = destinations.data?.find((d) => d.kind === "downloads")?.path ?? null;
  const savedDestination = subscription ? (subscription.destination ?? downloadsFolder) : null;
  const chosenDestination = destination ?? savedDestination ?? preferred?.path ?? null;
  const askRights = needsRightsBasis(provider);
  const intervals: number[] = [...INTERVALS];
  if (!isInterval(interval)) intervals.push(interval);
  const sinceDate = since === "keep" ? (subscription?.since ?? null) : daysAgo(SINCE[since]);

  const onError = (error: unknown) => {
    if (error instanceof ApiProblem && URL_CODES.includes(error.code)) {
      setUrlError(sourceProblem(error, { providers, provider }).title);
    }
  };
  const onSuccess = (saved: Subscription) => {
    toast.success(
      subscription
        ? t("sources.subscriptions.form.saved", { name: saved.name })
        : t("sources.subscriptions.form.created", { name: saved.name }),
    );
    onSaved?.(saved);
    onClose();
  };

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setUrlError(undefined);
    if (!provider || !kind) return;
    const rules = {
      import_mode: mode,
      since: mode === "new" ? sinceDate : null,
      interval_minutes: interval,
    };
    if (subscription) {
      const changes: SubscriptionChanges = {
        ...(name.trim() !== subscription.name && { name: name.trim() }),
        ...(mode !== subscription.import_mode && { import_mode: mode }),
        ...(rules.since !== subscription.since && { since: rules.since }),
        ...(interval !== subscription.interval_minutes && { interval_minutes: interval }),
        ...(chosenDestination !== savedDestination && {
          destination: requestedDestination(destinations.data, chosenDestination),
        }),
        ...(askRights && rights !== subscription.rights_basis && { rights_basis: rights }),
      };
      update.mutate(changes, { onSuccess, onError });
      return;
    }
    const created: NewSubscription = {
      provider_id: provider.id,
      kind,
      ...(kind === "search"
        ? {
            query: {
              text: text.trim(),
              channel: channel.trim() || null,
              include_future: false,
              order: "newest",
            },
          }
        : { url: url.trim() }),
      name: name.trim(),
      ...rules,
      item_order: "listing",
      max_entries: 1000,
      destination: requestedDestination(destinations.data, chosenDestination),
      priority: "normal",
      filename_template: "{title} [{id}]",
      ...(askRights && rights && { rights_basis: rights }),
      enabled: true,
    };
    create.mutate(created, { onSuccess, onError });
  };

  const failure =
    save.error && !(save.error instanceof ApiProblem && URL_CODES.includes(save.error.code))
      ? sourceProblem(save.error, { providers, provider })
      : undefined;

  if (!subscription && candidates.length === 0) {
    return (
      <Dialog
        title={t("sources.subscriptions.form.addTitle")}
        isOpen
        onOpenChange={(open) => {
          if (!open) onClose();
        }}
      >
        <div className="flex flex-col gap-4">
          <p>{t("sources.subscriptions.form.noProvider")}</p>
          <div>
            <LinkButton href="/sources/providers" variant="secondary">
              {t("sources.results.openProviders")}
            </LinkButton>
          </div>
        </div>
      </Dialog>
    );
  }

  return (
    <Dialog
      title={
        subscription
          ? t("sources.subscriptions.form.editTitle", { name: subscription.name })
          : t("sources.subscriptions.form.addTitle")
      }
      isOpen
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <Form
        onSubmit={submit}
        validationErrors={urlError ? { url: urlError } : {}}
        className="flex flex-col gap-6"
      >
        {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
        {!subscription && candidates.length > 1 && (
          <Select
            label={t("sources.subscriptions.form.provider")}
            value={provider?.id ?? null}
            onChange={(key) => {
              setProviderId(String(key));
              setUrlError(undefined);
            }}
            isRequired
          >
            {candidates.map((entry) => (
              <SelectItem key={entry.id} id={entry.id}>
                {entry.name}
              </SelectItem>
            ))}
          </Select>
        )}
        {!subscription && kinds.length > 1 && (
          <RadioGroup
            label={t("sources.subscriptions.form.kind")}
            value={kind ?? null}
            onChange={(value) => {
              setKindChoice(value as Kind);
              setUrlError(undefined);
            }}
            isRequired
          >
            {kinds.map((option) => (
              <Radio key={option} value={option}>
                {t(`sources.subscriptions.kinds.${option}`)}
              </Radio>
            ))}
          </RadioGroup>
        )}
        {!subscription && kind !== "search" && (
          <TextField
            label={
              kind === "channel"
                ? t("sources.subscriptions.form.channelLink")
                : t("sources.subscriptions.form.playlistLink")
            }
            description={t("sources.subscriptions.form.linkHelp", { name: provider?.name ?? "" })}
            name="url"
            type="url"
            value={url}
            onChange={(value) => {
              setUrl(value);
              setUrlError(undefined);
            }}
            isRequired
            maxLength={URL_MAX}
            verbatim
            autoComplete="off"
            validate={(value) => (value.trim() ? null : t("fields.required"))}
          />
        )}
        {!subscription && kind === "search" && (
          <>
            <TextField
              label={t("sources.subscriptions.form.searchFor")}
              description={t("sources.subscriptions.form.searchHelp")}
              name="text"
              value={text}
              onChange={setText}
              isRequired
              maxLength={SEARCH_TEXT_MAX}
              autoComplete="off"
              validate={(value) => (value.trim() ? null : t("fields.required"))}
            />
            <TextField
              label={t("sources.find.channel")}
              description={t("sources.find.channelHelp")}
              name="channel"
              value={channel}
              onChange={setChannel}
              maxLength={100}
              autoComplete="off"
            />
          </>
        )}
        {subscription && (
          <p className="text-body-sm text-fg-muted">
            {subscription.url ?? subscription.query?.text ?? ""}
          </p>
        )}
        <TextField
          label={t("sources.subscriptions.form.name")}
          description={t("sources.subscriptions.form.nameHelp")}
          name="name"
          value={name}
          onChange={setName}
          isRequired
          maxLength={SUBSCRIPTION_NAME_MAX}
          autoComplete="off"
          validate={(value) => (value.trim() ? null : t("fields.required"))}
        />
        <RadioGroup
          label={t("sources.subscriptions.form.mode")}
          value={mode}
          onChange={(value) => {
            setMode(value as ImportMode);
          }}
          isRequired
        >
          {IMPORT_MODES.map((option) => (
            <Radio
              key={option}
              value={option}
              description={t(`sources.subscriptions.modes.${option}.help`)}
            >
              {t(`sources.subscriptions.modes.${option}.label`)}
            </Radio>
          ))}
        </RadioGroup>
        {mode === "new" && (
          <Select
            label={t("sources.subscriptions.form.since")}
            value={since}
            onChange={(key) => {
              setSince(key as Since);
            }}
          >
            {[
              ...(subscription?.since
                ? [
                    <SelectItem key="keep" id="keep">
                      {t("sources.subscriptions.form.sinceKeep", {
                        date: new Intl.DateTimeFormat(format.locale, {
                          dateStyle: "medium",
                        }).format(new Date(`${subscription.since}T00:00:00`)),
                      })}
                    </SelectItem>,
                  ]
                : []),
              ...(Object.keys(SINCE) as (keyof typeof SINCE)[]).map((range) => (
                <SelectItem key={range} id={range}>
                  {t(`sources.subscriptions.sinceRanges.${range}`)}
                </SelectItem>
              )),
            ]}
          </Select>
        )}
        <Select
          label={t("sources.subscriptions.form.interval")}
          description={t("sources.subscriptions.form.intervalHelp")}
          value={String(interval)}
          onChange={(key) => {
            setInterval(Number(key));
          }}
        >
          {intervals.map((minutes) => (
            <SelectItem key={minutes} id={String(minutes)}>
              {intervalText(minutes)}
            </SelectItem>
          ))}
        </Select>
        {destinations.data ? (
          usable.length === 0 ? (
            <FormAlert title={t("sources.download.noDestination")}>
              {t("sources.download.noDestinationText")}
            </FormAlert>
          ) : (
            <Select
              label={t("sources.download.destination")}
              description={t("sources.subscriptions.form.destinationHelp")}
              value={chosenDestination}
              onChange={(key) => {
                setDestination(String(key));
              }}
              isRequired
            >
              {usable.map((entry) => (
                <SelectItem key={entry.path} id={entry.path}>
                  {destinationName(entry)}
                </SelectItem>
              ))}
            </Select>
          )
        ) : (
          <Skeleton className="h-16 w-full" />
        )}
        {askRights && (
          <RadioGroup
            label={t("sources.download.rights")}
            description={
              provider?.id === "youtube"
                ? t("sources.download.rightsYouTube")
                : t("sources.download.rightsHelp")
            }
            value={rights}
            onChange={(value) => {
              setRights(value as RightsBasis);
            }}
            isRequired
          >
            {RIGHTS_BASES.map((basis) => (
              <Radio key={basis} value={basis} description={t(`sources.rights.${basis}.help`)}>
                {t(`sources.rights.${basis}.label`)}
              </Radio>
            ))}
          </RadioGroup>
        )}
        <div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
          <Button variant="secondary" onPress={onClose} isDisabled={save.isPending}>
            {t("common.cancel")}
          </Button>
          <Button
            type="submit"
            variant="primary"
            isDisabled={!chosenDestination}
            isPending={save.isPending}
            pendingLabel={t("settings.saving")}
          >
            {subscription
              ? t("sources.subscriptions.form.save")
              : t("sources.subscriptions.form.addSubmit")}
          </Button>
        </div>
      </Form>
    </Dialog>
  );
}
