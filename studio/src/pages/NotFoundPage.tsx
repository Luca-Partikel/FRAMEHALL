import { ArrowLeft, MapPinOff } from "lucide-react";
import { useTranslation } from "react-i18next";

import { usePageTitle } from "../app/use-page-title";
import { LinkButton } from "../design-system/Button";
import { EmptyState } from "../design-system/StatePanel";

export function NotFoundPage() {
  const { t } = useTranslation();
  usePageTitle(t("notFound.pageTitle"));
  return (
    <>
      <h1 className="sr-only">{t("notFound.pageTitle")}</h1>
      <EmptyState
        icon={<MapPinOff />}
        title={t("notFound.title")}
        description={t("notFound.description")}
        action={
          <LinkButton href="/" variant="secondary" icon={<ArrowLeft aria-hidden="true" />}>
            {t("notFound.action")}
          </LinkButton>
        }
        className="mx-auto mt-12 max-w-xl"
      />
    </>
  );
}
