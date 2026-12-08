import { useTranslation } from "react-i18next";

import { usePageTitle } from "../../app/use-page-title";
import { PageHeader } from "../PageHeader";
import { SessionList } from "./SessionList";

/** The signed-in account's devices. */
export function DevicesPage() {
  const { t } = useTranslation();
  usePageTitle(t("accounts.devices.pageTitle"));
  return (
    <>
      <PageHeader
        title={t("accounts.devices.title")}
        description={<p>{t("accounts.devices.description")}</p>}
      />
      <div className="max-w-3xl">
        <SessionList />
      </div>
    </>
  );
}
