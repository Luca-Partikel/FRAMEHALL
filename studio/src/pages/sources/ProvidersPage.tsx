import { Check, ExternalLink, Settings2, X } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { usePermissions } from "../../api/permissions";
import {
  isTaskDone,
  type Provider,
  useProviderEnabled,
  useProviders,
  useProviderTask,
  useTask,
} from "../../api/sources";
import { useStickyError } from "../../api/use-sticky-error";
import { usePageTitle } from "../../app/use-page-title";
import { Badge } from "../../design-system/Badge";
import { Button } from "../../design-system/Button";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { Spinner } from "../../design-system/Spinner";
import { ErrorState } from "../../design-system/StatePanel";
import { Switch } from "../../design-system/Switch";
import { toast } from "../../design-system/toast-queue";
import { useFormat } from "../../i18n/format";
import { usePasswordGate } from "../accounts/password-gate";
import { PasswordDialog } from "../accounts/PasswordStep";
import { PrivateCopySection } from "./PrivateCopySection";
import { sourceCodeText, sourceProblem } from "./problems";
import { providerDescription, providerLimitations } from "./provider-text";
import { ProviderSettingsDialog } from "./ProviderSettingsDialog";

/** Every provider: what it offers, its rules, and (for the owner) its settings. */
export function ProvidersPage() {
  const { t } = useTranslation();
  usePageTitle(t("sources.providers.pageTitle"));
  const providers = useProviders();
  const failure = useStickyError(providers);
  const canConfigure = usePermissions()?.has("sources.configure") ?? false;

  if (!providers.data) {
    return failure ? (
      <ErrorState
        title={sourceProblem(failure).title}
        description={sourceProblem(failure).description}
        code={sourceProblem(failure).code}
        retrying={providers.isFetching}
        onRetry={() => void providers.refetch()}
      />
    ) : (
      <LoadingRegion label={t("sources.providers.loading")} className="flex flex-col gap-6">
        <Skeleton className="h-40 w-full max-w-3xl" />
        <Skeleton className="h-40 w-full max-w-3xl" />
      </LoadingRegion>
    );
  }

  return (
    <div className="flex max-w-3xl flex-col gap-10">
      <h2 className="sr-only">{t("sources.tabs.providers")}</h2>
      {!canConfigure && (
        <p className="text-body-sm text-fg-muted">{t("sources.providers.ownerOnly")}</p>
      )}
      {providers.data.map((provider) => (
        <ProviderSection key={provider.id} provider={provider} canConfigure={canConfigure} />
      ))}
    </div>
  );
}

/** The download rules of a provider, as sentences. */
function useRules(provider: Provider): string[] {
  const { t } = useTranslation();
  const rules = provider.downloads;
  const lines: string[] = [];
  if (!provider.capabilities.includes("download")) return [t("sources.providers.rules.none")];
  if (rules.own_storage) lines.push(t("sources.providers.rules.ownStorage"));
  if (rules.open_licenses.length > 0) {
    lines.push(
      t("sources.providers.rules.openLicenses", { licenses: rules.open_licenses.join(", ") }),
    );
  }
  if (rules.rights_bases.length > 0) lines.push(t("sources.providers.rules.rightsBasis"));
  if (rules.private_copy) lines.push(t("sources.providers.rules.privateCopy"));
  if (lines.length === 0) lines.push(t("sources.providers.rules.none"));
  return lines;
}

function ProviderSection({
  provider,
  canConfigure,
}: {
  provider: Provider;
  canConfigure: boolean;
}) {
  const { t } = useTranslation();
  const enabled = useProviderEnabled();
  const runTask = useProviderTask();
  const gate = usePasswordGate();
  const [taskIds, setTaskIds] = useState<{ test?: string; refresh?: string }>({});
  const [editing, setEditing] = useState(false);
  const rules = useRules(provider);
  const headingId = `provider-${provider.id}`;
  const canRefresh = provider.capabilities.includes("search");
  const termsUrl = provider.terms_url?.startsWith("https://") ? provider.terms_url : null;

  const toggle = (on: boolean, repeated = false) => {
    enabled.mutate(
      { providerId: provider.id, enabled: on },
      {
        onSuccess: (changed) => {
          toast.success(
            t(on ? "sources.providers.turnedOn" : "sources.providers.turnedOff", {
              name: changed.name,
            }),
          );
        },
        onError: (error) => {
          if (
            !repeated &&
            gate.asks(error, () => {
              toggle(on, true);
            })
          ) {
            return;
          }
          const message = sourceProblem(error);
          toast.error(message.title, message.description || undefined);
        },
      },
    );
  };

  const start = (kind: "test" | "refresh") => {
    runTask.mutate(
      { providerId: provider.id, kind },
      {
        onSuccess: (task) => {
          setTaskIds((current) => ({ ...current, [kind]: task.id }));
        },
        onError: (error) => {
          const message = sourceProblem(error);
          toast.error(message.title, message.description || undefined);
        },
      },
    );
  };

  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-5 border-t border-line pt-8">
      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-3">
          <h3 id={headingId} className="text-title-3 font-semibold text-fg">
            {provider.name}
          </h3>
          <Badge tone={provider.enabled ? "success" : "neutral"}>
            {provider.enabled ? t("sources.providers.on") : t("sources.providers.off")}
          </Badge>
        </div>
        <p className="text-body text-fg-muted">{providerDescription(provider)}</p>
      </div>

      <ul className="flex list-disc flex-col gap-1.5 ps-5 text-body-sm text-fg-muted">
        {providerLimitations(provider).map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>

      <div className="flex flex-col gap-1.5">
        <h4 className="text-body-sm font-medium text-fg">{t("sources.providers.rules.title")}</h4>
        {rules.map((line) => (
          <p key={line} className="text-body-sm text-fg-muted">
            {line}
          </p>
        ))}
      </div>

      {(provider.attribution ?? termsUrl) && (
        <div className="flex flex-col gap-1 text-caption text-fg-muted">
          {provider.attribution && <p>{provider.attribution}</p>}
          {termsUrl && (
            <p>
              <a
                href={termsUrl}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 rounded-xs font-medium text-accent underline decoration-accent/40 underline-offset-4 focus-ring hover:decoration-accent"
              >
                {t("sources.providers.terms", { name: provider.name })}
                <ExternalLink aria-hidden="true" className="size-3.5" />
                <span className="sr-only">{t("sources.providers.newWindow")}</span>
              </a>
            </p>
          )}
        </div>
      )}

      {canConfigure && (
        <Switch
          isSelected={provider.enabled}
          isDisabled={enabled.isPending}
          onChange={(on) => {
            toggle(on);
          }}
        >
          {t("sources.providers.enabled", { name: provider.name })}
        </Switch>
      )}

      <div className="flex flex-col gap-3">
        <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap">
          <Button
            variant="secondary"
            isPending={runTask.isPending && runTask.variables.kind === "test"}
            pendingLabel={t("sources.providers.test.starting")}
            onPress={() => {
              start("test");
            }}
          >
            {t("sources.providers.test.action")}
          </Button>
          {canRefresh && (
            <Button
              variant="secondary"
              isPending={runTask.isPending && runTask.variables.kind === "refresh"}
              pendingLabel={t("sources.providers.refresh.starting")}
              isDisabled={!provider.enabled}
              onPress={() => {
                start("refresh");
              }}
            >
              {t("sources.providers.refresh.action")}
            </Button>
          )}
          {canConfigure && (
            <Button
              variant="ghost"
              icon={<Settings2 aria-hidden="true" />}
              onPress={() => {
                setEditing(true);
              }}
              aria-label={t("sources.settings.openFor", { name: provider.name })}
            >
              {t("sources.settings.open")}
            </Button>
          )}
        </div>
        {!provider.enabled && (
          <p className="text-caption text-fg-muted">{t("sources.providers.test.disabledHint")}</p>
        )}
        {taskIds.test && <TaskResult taskId={taskIds.test} kind="test" />}
        {taskIds.refresh && <TaskResult taskId={taskIds.refresh} kind="refresh" />}
      </div>

      {provider.private_copy && (
        <PrivateCopySection
          provider={provider}
          privateCopy={provider.private_copy}
          canConfigure={canConfigure}
        />
      )}

      {editing && (
        <ProviderSettingsDialog
          provider={provider}
          onClose={() => {
            setEditing(false);
          }}
        />
      )}
      <PasswordDialog gate={gate} />
    </section>
  );
}

/** The outcome of a self-test or film-list refresh, followed until it is done. */
function TaskResult({ taskId, kind }: { taskId: string; kind: "test" | "refresh" }) {
  const { t } = useTranslation();
  const { locale } = useFormat();
  const task = useTask(taskId);
  const failure = useStickyError(task);
  const data = task.data;

  if (!data || !isTaskDone(data)) {
    if (failure && !data) {
      return (
        <p role="status" className="text-body-sm text-danger">
          {sourceProblem(failure).title}
        </p>
      );
    }
    return (
      <div role="status" className="flex items-center gap-3 text-body-sm text-fg-muted">
        <Spinner label={t(`sources.providers.${kind}.running`)} />
        <span>{t(`sources.providers.${kind}.running`)}</span>
      </div>
    );
  }
  if (data.state === "failed") {
    return (
      <p role="status" className="text-body-sm text-danger">
        {t(`sources.providers.${kind}.failed`, { reason: sourceCodeText(data.error?.code ?? "") })}
      </p>
    );
  }
  if (kind === "refresh") {
    const result = data.refresh;
    return (
      <p role="status" className="text-body-sm text-fg">
        {result?.updated
          ? t("sources.providers.refresh.updated", {
              count: result.entries ?? 0,
              entries: new Intl.NumberFormat(locale).format(result.entries ?? 0),
            })
          : t("sources.providers.refresh.current")}
      </p>
    );
  }
  const result = data.self_test;
  return (
    <div role="status" className="flex flex-col gap-2 text-body-sm">
      <p className={result?.passed ? "text-fg" : "text-danger"}>
        {result?.passed
          ? t("sources.providers.test.passed")
          : t("sources.providers.test.notPassed")}
      </p>
      {result && result.checks.length > 0 && (
        <ul className="flex flex-col gap-1">
          {result.checks.map((check) => (
            <li key={check.name} className="flex items-start gap-2 text-fg-muted">
              {check.passed ? (
                <Check aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-success" />
              ) : (
                <X aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-danger" />
              )}
              <span className="min-w-0 break-words">
                <span className="sr-only">
                  {check.passed
                    ? t("sources.providers.test.checkPassed")
                    : t("sources.providers.test.checkFailed")}{" "}
                </span>
                {check.name}
                {check.detail && `: ${check.detail}`}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
