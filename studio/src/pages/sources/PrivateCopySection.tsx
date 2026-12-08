import { type SyntheticEvent, useMemo, useState } from "react";
import { Form } from "react-aria-components";
import { useTranslation } from "react-i18next";

import { ApiProblem } from "../../api/problem";
import { type Provider, usePrivateCopy, useProviderConfig } from "../../api/sources";
import { Badge } from "../../design-system/Badge";
import { Button } from "../../design-system/Button";
import { ConfirmDialog } from "../../design-system/Dialog";
import { TextField } from "../../design-system/TextField";
import { toast } from "../../design-system/toast-queue";
import { useFormat } from "../../i18n/format";
import { usePasswordGate } from "../accounts/password-gate";
import { PasswordDialog } from "../accounts/PasswordStep";
import { sourceProblem } from "./problems";

type PrivateCopy = NonNullable<Provider["private_copy"]>;

const COUNTRY = /^[A-Za-z]{2}$/;

/** A country's name in Studio's language, or `undefined` for a code Intl does not know. */
function useCountryName() {
  const { locale } = useFormat();
  const names = useMemo(() => new Intl.DisplayNames([locale], { type: "region" }), [locale]);
  return (code: string) => {
    if (!COUNTRY.test(code)) return undefined;
    try {
      const name = names.of(code.toUpperCase());
      return name && name !== code.toUpperCase() ? name : undefined;
    } catch {
      return undefined;
    }
  };
}

/**
 * The owner's confirmation that copies of public broadcasters' programmes are made for
 * private use only, in the server's country (owner decision, PROVIDERS.md Q3). Without it
 * those programmes are shown as links only.
 */
export function PrivateCopySection({
  provider,
  privateCopy,
  canConfigure,
}: {
  provider: Provider;
  privateCopy: PrivateCopy;
  canConfigure: boolean;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const countryName = useCountryName();
  const saveConfig = useProviderConfig();
  const confirm = usePrivateCopy();
  const gate = usePasswordGate();
  const [country, setCountry] = useState(privateCopy.server_country ?? "");
  const [countryError, setCountryError] = useState<string>();
  const [asking, setAsking] = useState<"confirm" | "withdraw" | null>(null);
  const headingId = `private-copy-${provider.id}`;
  const saved = privateCopy.server_country;
  const savedName = saved ? (countryName(saved) ?? saved) : undefined;
  const typed = country.trim().toUpperCase();
  const changed = typed !== (saved ?? "");

  const saveCountry = (repeated = false) => {
    setCountryError(undefined);
    saveConfig.mutate(
      {
        providerId: provider.id,
        config: { ...(provider.config ?? {}), server_country: typed || null },
      },
      {
        onSuccess: () => {
          toast.success(t("sources.privateCopy.countrySaved"));
        },
        onError: (error) => {
          if (
            !repeated &&
            gate.asks(error, () => {
              saveCountry(true);
            })
          ) {
            return;
          }
          if (error instanceof ApiProblem && error.code === "invalid_provider_config") {
            setCountryError(t("sources.privateCopy.countryInvalid"));
            return;
          }
          const message = sourceProblem(error);
          toast.error(message.title, message.description || undefined);
        },
      },
    );
  };

  const setConfirmed = (on: boolean, repeated = false) => {
    confirm.mutate(
      { providerId: provider.id, confirm: on },
      {
        onSuccess: () => {
          toast.success(
            on ? t("sources.privateCopy.confirmedToast") : t("sources.privateCopy.withdrawnToast"),
          );
        },
        onError: (error) => {
          if (
            !repeated &&
            gate.asks(error, () => {
              setConfirmed(on, true);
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

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (typed && !COUNTRY.test(typed)) {
      setCountryError(t("sources.privateCopy.countryInvalid"));
      return;
    }
    saveCountry();
  };

  return (
    <section
      aria-labelledby={headingId}
      className="flex flex-col gap-4 rounded-lg bg-surface-raised p-5 ring-1 ring-line ring-inset"
    >
      <div className="flex flex-wrap items-center gap-3">
        <h4 id={headingId} className="text-body font-semibold text-fg">
          {t("sources.privateCopy.title")}
        </h4>
        <Badge tone={privateCopy.confirmed ? "success" : "warning"}>
          {privateCopy.confirmed
            ? t("sources.privateCopy.confirmed")
            : t("sources.privateCopy.notConfirmed")}
        </Badge>
      </div>
      <p className="text-body-sm text-fg-muted">{t("sources.privateCopy.help")}</p>
      {privateCopy.confirmed ? (
        <p className="text-body-sm text-fg">
          {t("sources.privateCopy.confirmedBy", {
            user: privateCopy.confirmed_by ?? "",
            time: privateCopy.confirmed_at ? format.dateTime(privateCopy.confirmed_at) : "",
            country: savedName ?? "",
          })}
        </p>
      ) : (
        <p className="text-body-sm text-fg">{t("sources.privateCopy.linksOnly")}</p>
      )}

      {canConfigure ? (
        <>
          <Form
            onSubmit={submit}
            validationErrors={countryError ? { server_country: countryError } : {}}
            className="flex flex-col gap-3 sm:flex-row sm:items-start"
          >
            <TextField
              label={t("sources.privateCopy.country")}
              description={
                COUNTRY.test(typed) && countryName(typed)
                  ? t("sources.privateCopy.countryIs", { country: countryName(typed) })
                  : t("sources.privateCopy.countryHelp")
              }
              name="server_country"
              value={country}
              onChange={(value) => {
                setCountry(value);
                setCountryError(undefined);
              }}
              maxLength={2}
              autoComplete="off"
              verbatim
              className="sm:w-64"
            />
            <Button
              type="submit"
              variant="secondary"
              className="sm:mt-7"
              isDisabled={!changed}
              isPending={saveConfig.isPending}
              pendingLabel={t("settings.saving")}
            >
              {t("sources.privateCopy.saveCountry")}
            </Button>
          </Form>
          {privateCopy.confirmed && (
            <p className="text-caption text-fg-muted">{t("sources.privateCopy.countryChange")}</p>
          )}
          <div className="flex flex-col gap-3 sm:flex-row">
            {privateCopy.confirmed ? (
              <Button
                variant="secondary"
                isPending={confirm.isPending}
                pendingLabel={t("settings.saving")}
                onPress={() => {
                  setAsking("withdraw");
                }}
              >
                {t("sources.privateCopy.withdraw")}
              </Button>
            ) : (
              <Button
                variant="primary"
                isDisabled={!saved || changed}
                isPending={confirm.isPending}
                pendingLabel={t("settings.saving")}
                onPress={() => {
                  setAsking("confirm");
                }}
              >
                {t("sources.privateCopy.confirm")}
              </Button>
            )}
          </div>
          {!privateCopy.confirmed && !saved && (
            <p className="text-caption text-fg-muted">{t("sources.privateCopy.countryFirst")}</p>
          )}
        </>
      ) : (
        <p className="text-caption text-fg-muted">{t("sources.privateCopy.ownerOnly")}</p>
      )}

      <ConfirmDialog
        title={t("sources.privateCopy.confirmTitle")}
        confirmLabel={t("sources.privateCopy.confirmAction")}
        isOpen={asking === "confirm"}
        onOpenChange={(open) => {
          if (!open) setAsking(null);
        }}
        onConfirm={() => {
          setConfirmed(true);
        }}
      >
        <div className="flex flex-col gap-3">
          <p>{t("sources.privateCopy.confirmText", { country: savedName ?? "" })}</p>
          <ul className="flex list-disc flex-col gap-1.5 ps-5">
            <li>{t("sources.privateCopy.confirmPoint1")}</li>
            <li>{t("sources.privateCopy.confirmPoint2", { country: savedName ?? "" })}</li>
            <li>{t("sources.privateCopy.confirmPoint3")}</li>
          </ul>
          <p>{t("sources.privateCopy.confirmRecorded")}</p>
        </div>
      </ConfirmDialog>
      <ConfirmDialog
        title={t("sources.privateCopy.withdrawTitle")}
        confirmLabel={t("sources.privateCopy.withdraw")}
        tone="danger"
        isOpen={asking === "withdraw"}
        onOpenChange={(open) => {
          if (!open) setAsking(null);
        }}
        onConfirm={() => {
          setConfirmed(false);
        }}
      >
        {t("sources.privateCopy.withdrawText")}
      </ConfirmDialog>
      <PasswordDialog gate={gate} />
    </section>
  );
}
