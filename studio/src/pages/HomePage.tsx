import { Link } from "react-router";

import { useSystemInfo } from "../api/system";
import { usePageTitle } from "../app/use-page-title";
import { PageHeader } from "./PageHeader";
import { ServerOverview } from "./ServerOverview";

const planned = [
  {
    title: "Users, profiles and sessions",
    text: "Invite people, manage their profiles and PINs, and sign out devices you no longer use.",
  },
  {
    title: "Server settings",
    text: "Name your server and choose how it is reached, once Core offers its settings.",
  },
  {
    title: "Server dashboard",
    text: "Streams, jobs and downloads, shown only from live server data.",
  },
];

/** The start page: the connected server's health and what Studio does not do yet. */
export function HomePage() {
  usePageTitle("Overview");
  const info = useSystemInfo();
  const server = info.data;

  return (
    <>
      <PageHeader
        title={server?.server_name ?? "Your server"}
        description={
          server ? (
            <p>
              {server.product} Core {server.version}, API {server.api_version}
            </p>
          ) : undefined
        }
      />

      <div className="grid gap-12 lg:grid-cols-[minmax(0,7fr)_minmax(0,5fr)] lg:gap-16">
        <section aria-labelledby="health-heading">
          <h2 id="health-heading" className="mb-4 text-title-3 font-semibold text-fg">
            Health
          </h2>
          <ServerOverview />
        </section>

        <section aria-labelledby="planned-heading">
          <h2 id="planned-heading" className="text-title-3 font-semibold text-fg">
            Not in Studio yet
          </h2>
          <p className="mt-1 text-body-sm text-fg-muted">
            Each arrives when Core provides what it needs.
          </p>
          <ul className="mt-4 border-t border-line">
            {planned.map((item) => (
              <li key={item.title} className="border-b border-line py-3.5">
                <p className="text-body font-medium text-fg">{item.title}</p>
                <p className="mt-0.5 text-body-sm text-fg-muted">{item.text}</p>
              </li>
            ))}
          </ul>
          <p className="mt-6 text-body-sm text-fg-muted">
            Colours, type and components are in the{" "}
            <Link
              to="/design-system"
              className="rounded-xs font-medium text-accent underline decoration-accent/40 underline-offset-4 focus-ring hover:decoration-accent"
            >
              design system
            </Link>
            .
          </p>
        </section>
      </div>
    </>
  );
}
