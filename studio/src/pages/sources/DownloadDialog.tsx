import { type SyntheticEvent, useState } from "react";
import { Form } from "react-aria-components";
import { useTranslation } from "react-i18next";

import { ApiProblem } from "../../api/problem";
import {
  type FoundItem,
  type Provider,
  RIGHTS_BASES,
  type RightsBasis,
  useCreateDownload,
  useDestinations,
} from "../../api/sources";
import { Button } from "../../design-system/Button";
import { Dialog } from "../../design-system/Dialog";
import { FormAlert } from "../../design-system/FormAlert";
import { Radio, RadioGroup } from "../../design-system/RadioGroup";
import { Select, SelectItem } from "../../design-system/Select";
import { Skeleton } from "../../design-system/Skeleton";
import { toast } from "../../design-system/toast-queue";
import { destinationName, requestedDestination } from "./destinations";
import { isDownloadReason, sourceProblem } from "./problems";

export interface DownloadDialogProps {
  /** The finished lookup or search the item comes from. */
  taskId: string;
  item: FoundItem;
  provider: Provider | undefined;
  onClose: () => void;
}

/** Where to save a found item, and the rights basis when the provider needs one. */
export function DownloadDialog({ taskId, item, provider, onClose }: DownloadDialogProps) {
  const { t } = useTranslation();
  const destinations = useDestinations();
  const create = useCreateDownload();
  const usable = (destinations.data ?? []).filter((destination) => destination.usable);
  // Media that should appear in a library goes to that library's import folder first.
  const preferred = usable.find((d) => d.kind === "library") ?? usable[0];
  const [destination, setDestination] = useState<string | null>(null);
  const chosen = destination ?? preferred?.path ?? null;
  const needsRights = item.download.reason === "rights_basis_required";
  const [rights, setRights] = useState<RightsBasis | null>(null);

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!chosen) return;
    create.mutate(
      {
        task_id: taskId,
        external_id: item.external_id,
        destination: requestedDestination(destinations.data, chosen),
        priority: "normal",
        options: {},
        filename_template: "{title}",
        ...(needsRights && rights && { rights_basis: rights }),
      },
      {
        onSuccess: (download) => {
          toast.success(t("sources.download.started", { title: download.title }));
          onClose();
        },
      },
    );
  };

  const failure = create.error ? sourceProblem(create.error, { provider }) : undefined;
  const refusal =
    create.error instanceof ApiProblem && create.error.code === "download_not_permitted"
      ? create.error.reason
      : undefined;
  const unusable = (destinations.data ?? []).filter((d) => !d.usable);

  return (
    <Dialog
      title={t("sources.download.title")}
      description={item.title}
      isOpen
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <Form onSubmit={submit} className="flex flex-col gap-6">
        {failure && (
          <FormAlert title={failure.title}>
            {refusal && isDownloadReason(refusal)
              ? t(`sources.reasons.${refusal}`)
              : failure.description}
          </FormAlert>
        )}
        {destinations.data ? (
          usable.length === 0 ? (
            <FormAlert title={t("sources.download.noDestination")}>
              {t("sources.download.noDestinationText")}
            </FormAlert>
          ) : (
            <Select
              label={t("sources.download.destination")}
              description={t("sources.download.destinationHelp")}
              value={chosen}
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
        {unusable.some((d) => d.problem === "no_library") && (
          <p className="text-caption text-fg-muted">{t("sources.download.importHint")}</p>
        )}
        {needsRights && (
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
          <Button variant="secondary" onPress={onClose} isDisabled={create.isPending}>
            {t("common.cancel")}
          </Button>
          <Button
            type="submit"
            variant="primary"
            isDisabled={!chosen}
            isPending={create.isPending}
            pendingLabel={t("sources.download.starting")}
          >
            {t("sources.download.start")}
          </Button>
        </div>
      </Form>
    </Dialog>
  );
}
