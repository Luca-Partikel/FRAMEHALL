import { type SyntheticEvent, useState } from "react";
import { Form } from "react-aria-components";
import { useTranslation } from "react-i18next";

import { ApiProblem } from "../../api/problem";
import { type Provider, useProviderConfig } from "../../api/sources";
import { Button } from "../../design-system/Button";
import { Checkbox } from "../../design-system/Checkbox";
import { Dialog } from "../../design-system/Dialog";
import { FormAlert } from "../../design-system/FormAlert";
import { Select, SelectItem } from "../../design-system/Select";
import { TextField } from "../../design-system/TextField";
import { toast } from "../../design-system/toast-queue";
import { usePasswordGate } from "../accounts/password-gate";
import { PasswordStep } from "../accounts/PasswordStep";
import { sourceProblem } from "./problems";
import {
  defaultOf,
  help,
  initialValue,
  invalidText,
  label,
  parse,
  settingsOf,
  type Value,
  valueLabel,
} from "./settings-schema";

/** Changes a provider's settings (the owner, with the password confirmed). */
export function ProviderSettingsDialog({
  provider,
  onClose,
}: {
  provider: Provider;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const save = useProviderConfig();
  const gate = usePasswordGate();
  const settings = settingsOf(provider);
  const current = provider.config ?? {};
  const [values, setValues] = useState<Record<string, Value>>(() =>
    Object.fromEntries(
      settings.map((setting) => [
        setting.name,
        initialValue(setting, current[setting.name] ?? defaultOf(provider, setting.name)),
      ]),
    ),
  );
  const [serverErrors, setServerErrors] = useState<Record<string, string>>({});

  const send = (config: Record<string, unknown>, repeated = false) => {
    setServerErrors({});
    save.mutate(
      { providerId: provider.id, config },
      {
        onSuccess: (changed) => {
          toast.success(t("sources.settings.saved", { name: changed.name }));
          onClose();
        },
        onError: (error) => {
          if (
            !repeated &&
            gate.asks(error, () => {
              send(config, true);
            })
          ) {
            return;
          }
          if (error instanceof ApiProblem && error.code === "invalid_provider_config") {
            const fields: Record<string, string> = {};
            for (const entry of error.configErrors) {
              const name = entry.field.split(".")[0] ?? entry.field;
              const setting = settings.find((s) => s.name === name);
              if (setting) fields[name] = invalidText(setting);
            }
            setServerErrors(fields);
          }
        },
      },
    );
  };

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    // Settings Studio does not show (objects, secrets) go back as Core sent them.
    const config: Record<string, unknown> = { ...current };
    for (const setting of settings) {
      const parsed = parse(setting, values[setting.name] ?? "");
      if (parsed === undefined) return;
      config[setting.name] = parsed;
    }
    send(config);
  };

  const failure =
    save.error &&
    !(
      save.error instanceof ApiProblem && ["reauthentication_required"].includes(save.error.code)
    ) &&
    !(
      save.error instanceof ApiProblem &&
      save.error.code === "invalid_provider_config" &&
      Object.keys(serverErrors).length > 0
    )
      ? sourceProblem(save.error)
      : undefined;

  const update = (name: string, value: Value) => {
    setValues((existing) => ({ ...existing, [name]: value }));
    setServerErrors(({ [name]: _removed, ...rest }) => rest);
  };

  return (
    <Dialog
      title={
        gate.needed
          ? t("accounts.password.title")
          : t("sources.settings.title", { name: provider.name })
      }
      isOpen
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      {gate.needed ? (
        <PasswordStep onConfirmed={gate.confirmed} onCancel={gate.cancel} />
      ) : (
        <Form onSubmit={submit} validationErrors={serverErrors} className="flex flex-col gap-6">
          {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
          {settings.length === 0 && (
            <p className="text-body text-fg-muted">{t("sources.settings.none")}</p>
          )}
          {settings.map((setting) => {
            const value = values[setting.name] ?? "";
            if (setting.kind === "boolean") {
              return (
                <div key={setting.name} className="flex flex-col gap-1.5">
                  <Checkbox
                    name={setting.name}
                    isSelected={value === true}
                    onChange={(selected) => {
                      update(setting.name, selected);
                    }}
                  >
                    {label(setting.name)}
                  </Checkbox>
                  {help(setting.name) && (
                    <p className="ps-8 text-caption text-fg-muted">{help(setting.name)}</p>
                  )}
                </div>
              );
            }
            if (setting.kind === "choice") {
              return (
                <Select
                  key={setting.name}
                  label={label(setting.name)}
                  description={help(setting.name)}
                  name={setting.name}
                  value={String(value)}
                  onChange={(key) => {
                    update(setting.name, String(key));
                  }}
                >
                  {setting.values.map((option) => (
                    <SelectItem key={option} id={option}>
                      {valueLabel(option)}
                    </SelectItem>
                  ))}
                </Select>
              );
            }
            return (
              <TextField
                key={setting.name}
                label={label(setting.name)}
                description={help(setting.name)}
                name={setting.name}
                value={String(value)}
                onChange={(text) => {
                  update(setting.name, text);
                }}
                inputMode={setting.kind === "integer" ? "numeric" : undefined}
                verbatim={setting.kind !== "integer"}
                autoComplete="off"
                isRequired={setting.kind === "integer"}
                validate={(text) =>
                  parse(setting, text) === undefined ? invalidText(setting) : null
                }
              />
            );
          })}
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
              {t("sources.settings.save")}
            </Button>
          </div>
        </Form>
      )}
    </Dialog>
  );
}
