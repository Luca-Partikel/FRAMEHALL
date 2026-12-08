import { Trans, useTranslation } from "react-i18next";
import { Link } from "react-router";

import { useSystemInfo } from "../api/system";
import { usePageTitle } from "../app/use-page-title";
import { PageHeader } from "./PageHeader";
import { ServerOverview } from "./ServerOverview";

const planned = ["users", "settings", "dashboard"] as const;

/** The start page: the connected server's health and what Studio does not do yet. */
export function HomePage() {
  const { t } = useTranslation();
  usePageTitle(t("home.pageTitle"));
  const info = useSystemInfo();
  const server = info.data;

  return (
    <>
      <PageHeader
        title={server?.server_name ?? t("home.yourServer")}
        description={
          server ? (
            <p>
              {t("home.version", {
                product: server.product,
                version: server.version,
                api: server.api_version,
              })}
            </p>
          ) : undefined
        }
      />

      <div className="grid gap-12 lg:grid-cols-[minmax(0,7fr)_minmax(0,5fr)] lg:gap-16">
        <section aria-labelledby="health-heading">
          <h2 id="health-heading" className="mb-4 text-title-3 font-semibold text-fg">
            {t("home.health")}
          </h2>
          <ServerOverview />
        </section>

        <section aria-labelledby="planned-heading">
          <h2 id="planned-heading" className="text-title-3 font-semibold text-fg">
            {t("home.plannedHeading")}
          </h2>
          <p className="mt-1 text-body-sm text-fg-muted">{t("home.plannedText")}</p>
          <ul className="mt-4 border-t border-line">
            {planned.map((item) => (
              <li key={item} className="border-b border-line py-3.5">
                <p className="text-body font-medium text-fg">{t(`home.planned.${item}.title`)}</p>
                <p className="mt-0.5 text-body-sm text-fg-muted">
                  {t(`home.planned.${item}.text`)}
                </p>
              </li>
            ))}
          </ul>
          <p className="mt-6 text-body-sm text-fg-muted">
            <Trans
              i18nKey="home.designSystem"
              components={{
                gallery: (
                  <Link
                    to="/design-system"
                    className="rounded-xs font-medium text-accent underline decoration-accent/40 underline-offset-4 focus-ring hover:decoration-accent"
                  />
                ),
              }}
            />
          </p>
        </section>
      </div>
    </>
  );
}
