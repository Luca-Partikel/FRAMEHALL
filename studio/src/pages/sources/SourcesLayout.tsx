import { useTranslation } from "react-i18next";
import { Outlet } from "react-router";

import { TabNav } from "../../design-system/TabNav";
import { PageHeader } from "../PageHeader";

/** The Source Manager: finding, downloading and following media from providers. */
export function SourcesLayout() {
  const { t } = useTranslation();
  return (
    <>
      <PageHeader title={t("sources.title")} description={<p>{t("sources.description")}</p>} />
      <TabNav
        label={t("sources.title")}
        items={[
          { to: "/sources", label: t("sources.tabs.find"), end: true },
          { to: "/sources/downloads", label: t("sources.tabs.downloads") },
          { to: "/sources/subscriptions", label: t("sources.tabs.subscriptions") },
          { to: "/sources/providers", label: t("sources.tabs.providers") },
        ]}
      />
      <Outlet />
    </>
  );
}
