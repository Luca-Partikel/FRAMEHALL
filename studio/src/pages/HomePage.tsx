import { ArrowRight, SwatchBook } from "lucide-react";

import { usePageTitle } from "../app/use-page-title";
import { Badge } from "../design-system/Badge";
import { LinkButton } from "../design-system/Button";
import { PageHeader } from "./PageHeader";
import { ServerOverview } from "./ServerOverview";

const upcoming = [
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
    text: "Health, streams, jobs and downloads, shown only from live server data.",
  },
];

export function HomePage() {
  usePageTitle("Overview");
  return (
    <>
      <PageHeader
        eyebrow="FRAMEHALL Studio"
        title="Your Personal Cinema."
        description={
          <p>
            Studio is in early development. It signs you in with your profile, shows your
            server&rsquo;s status and presents the design system that every FRAMEHALL screen is
            built from. More appears here as Core provides it.
          </p>
        }
      />

      <section
        aria-labelledby="server-heading"
        className="mb-6 rounded-xl bg-surface p-6 ring-1 ring-line ring-inset"
      >
        <h2 id="server-heading" className="mb-5 eyebrow text-fg-subtle">
          Your server
        </h2>
        <ServerOverview />
      </section>

      <div className="grid gap-6 lg:grid-cols-5">
        <section
          aria-labelledby="available-heading"
          className="flex flex-col gap-4 rounded-xl bg-surface p-6 ring-1 ring-line ring-inset lg:col-span-2"
        >
          <div className="grid size-11 place-items-center rounded-lg bg-accent-subtle text-accent">
            <SwatchBook aria-hidden="true" className="size-5" />
          </div>
          <div>
            <h2 id="available-heading" className="text-title-2 font-semibold text-fg">
              Design system
            </h2>
            <p className="mt-1.5 text-body text-fg-muted">
              Colour, type, spacing and motion tokens, and the components for buttons, fields,
              artwork, dialogs, navigation and feedback, with their states.
            </p>
          </div>
          <LinkButton
            href="/design-system"
            variant="primary"
            className="mt-auto self-start"
            icon={<ArrowRight aria-hidden="true" />}
          >
            Open the gallery
          </LinkButton>
        </section>

        <section
          aria-labelledby="upcoming-heading"
          className="rounded-xl bg-surface p-6 ring-1 ring-line ring-inset lg:col-span-3"
        >
          <h2 id="upcoming-heading" className="text-title-2 font-semibold text-fg">
            Coming next
          </h2>
          <ul className="mt-4 divide-y divide-line">
            {upcoming.map((item) => (
              <li key={item.title} className="flex items-start justify-between gap-4 py-4">
                <div>
                  <p className="text-body font-medium text-fg">{item.title}</p>
                  <p className="mt-0.5 text-body-sm text-fg-muted">{item.text}</p>
                </div>
                <Badge tone="neutral" className="mt-0.5 shrink-0">
                  Planned
                </Badge>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </>
  );
}
