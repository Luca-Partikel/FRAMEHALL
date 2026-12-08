import { Link2, Search } from "lucide-react";
import { type SyntheticEvent, useState } from "react";
import { Form } from "react-aria-components";
import { useTranslation } from "react-i18next";

import {
  type LookupRequest,
  SEARCH_TEXT_MAX,
  URL_MAX,
  useProviders,
  useStartLookup,
} from "../../api/sources";
import { usePermissions } from "../../api/permissions";
import { usePageTitle } from "../../app/use-page-title";
import { Button, LinkButton } from "../../design-system/Button";
import { FormAlert } from "../../design-system/FormAlert";
import { Select, SelectItem } from "../../design-system/Select";
import { TextField } from "../../design-system/TextField";
import { LookupResults } from "./LookupResults";
import { sourceProblem } from "./problems";

/** Finding something to download: by its link, or by searching a provider. */
export function FindPage() {
  const { t } = useTranslation();
  usePageTitle(t("sources.find.pageTitle"));
  const providers = useProviders();
  const permissions = usePermissions();
  const start = useStartLookup();
  const [taskId, setTaskId] = useState<string | null>(null);
  const [last, setLast] = useState<LookupRequest | null>(null);
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [channel, setChannel] = useState("");
  const searchable = (providers.data ?? []).filter((p) => p.capabilities.includes("search"));
  const [providerId, setProviderId] = useState<string | null>(null);
  const chosen = searchable.find((p) => p.id === providerId) ?? searchable[0];

  const run = (lookup: LookupRequest) => {
    setLast(lookup);
    setTaskId(null);
    start.mutate(lookup, {
      onSuccess: (task) => {
        setTaskId(task.id);
      },
    });
  };

  const lookUp = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    run({ kind: "url", url: url.trim() });
  };

  const search = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!chosen) return;
    run({
      kind: "search",
      provider_id: chosen.id,
      query: {
        text: text.trim(),
        channel: channel.trim() || null,
        include_future: false,
        order: "newest",
      },
    });
  };

  const failure = start.error
    ? sourceProblem(start.error, { providers: providers.data })
    : undefined;
  // The owner can turn on the provider that a link belongs to.
  const providerOff =
    failure?.code === "provider_disabled" && permissions?.has("sources.configure") === true;
  const failedKind = start.variables?.kind;

  return (
    <div className="flex max-w-3xl flex-col gap-10">
      <div className="grid gap-10 lg:grid-cols-2">
        <section aria-labelledby="find-link" className="flex flex-col gap-4">
          <h2 id="find-link" className="text-title-3 font-semibold text-fg">
            {t("sources.find.linkTitle")}
          </h2>
          <Form onSubmit={lookUp} className="flex flex-col gap-4">
            {failure && failedKind === "url" && (
              <FormAlert
                title={failure.title}
                action={
                  providerOff && (
                    <LinkButton href="/sources/providers" variant="secondary" size="sm">
                      {t("sources.results.openProviders")}
                    </LinkButton>
                  )
                }
              >
                {failure.description}
              </FormAlert>
            )}
            <TextField
              label={t("sources.find.link")}
              description={t("sources.find.linkHelp")}
              name="url"
              type="url"
              inputMode="url"
              value={url}
              onChange={setUrl}
              isRequired
              maxLength={URL_MAX}
              autoComplete="off"
              verbatim
              // The browser words a bad link in the device's language: Studio uses its own.
              errorMessage={(validation) =>
                validation.validationDetails.valueMissing
                  ? t("fields.required")
                  : t("fields.invalidLink")
              }
            />
            <div>
              <Button
                type="submit"
                variant="primary"
                icon={<Link2 aria-hidden="true" />}
                isPending={start.isPending && failedKind === "url"}
                pendingLabel={t("sources.find.starting")}
              >
                {t("sources.find.lookUp")}
              </Button>
            </div>
          </Form>
        </section>

        <section aria-labelledby="find-search" className="flex flex-col gap-4">
          <h2 id="find-search" className="text-title-3 font-semibold text-fg">
            {t("sources.find.searchTitle")}
          </h2>
          {searchable.length === 0 ? (
            <p className="text-body-sm text-fg-muted">{t("sources.find.noSearch")}</p>
          ) : (
            <Form onSubmit={search} className="flex flex-col gap-4">
              {failure && failedKind === "search" && (
                <FormAlert title={failure.title}>{failure.description}</FormAlert>
              )}
              {searchable.length > 1 && (
                <Select
                  label={t("sources.find.provider")}
                  value={chosen?.id ?? null}
                  onChange={(key) => {
                    setProviderId(String(key));
                  }}
                >
                  {searchable.map((provider) => (
                    <SelectItem key={provider.id} id={provider.id}>
                      {provider.name}
                    </SelectItem>
                  ))}
                </Select>
              )}
              <TextField
                label={
                  searchable.length > 1
                    ? t("sources.find.searchFor")
                    : t("sources.find.searchIn", { provider: chosen?.name ?? "" })
                }
                name="text"
                type="search"
                value={text}
                onChange={setText}
                isRequired
                maxLength={SEARCH_TEXT_MAX}
                autoComplete="off"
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
              {chosen && !chosen.enabled && (
                <p className="text-body-sm text-warning">
                  {t("sources.find.disabled", { provider: chosen.name })}
                </p>
              )}
              <div>
                <Button
                  type="submit"
                  variant="secondary"
                  icon={<Search aria-hidden="true" />}
                  isPending={start.isPending && failedKind === "search"}
                  pendingLabel={t("sources.find.starting")}
                >
                  {t("sources.find.search")}
                </Button>
              </div>
            </Form>
          )}
        </section>
      </div>

      {taskId && (
        <LookupResults
          taskId={taskId}
          providers={providers.data ?? []}
          onRetry={
            last
              ? () => {
                  run(last);
                }
              : undefined
          }
        />
      )}
    </div>
  );
}
