import { Heart, LogOut, Play, Plus, Settings, Trash2, UsersRound } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { usePageTitle } from "../../app/use-page-title";
import { Avatar } from "../../design-system/Avatar";
import { BackdropCard } from "../../design-system/BackdropCard";
import { Badge } from "../../design-system/Badge";
import { Button, IconButton, LinkButton } from "../../design-system/Button";
import { Checkbox } from "../../design-system/Checkbox";
import { ConfirmDialog, Dialog, DialogTrigger } from "../../design-system/Dialog";
import { Hero } from "../../design-system/Hero";
import { Menu, MenuItem, MenuSeparator, MenuTrigger } from "../../design-system/Menu";
import { NavItem, NavSection } from "../../design-system/Navigation";
import { PasswordField } from "../../design-system/PasswordField";
import { PinField } from "../../design-system/PinField";
import { PosterCard } from "../../design-system/PosterCard";
import { SearchField } from "../../design-system/SearchField";
import { LoadingRegion, PosterCardSkeleton, Skeleton } from "../../design-system/Skeleton";
import { Spinner } from "../../design-system/Spinner";
import { EmptyState, ErrorState } from "../../design-system/StatePanel";
import { Switch } from "../../design-system/Switch";
import { TextField } from "../../design-system/TextField";
import { toast } from "../../design-system/toast-queue";
import { parseTokens } from "../../design-system/tokens";
import tokensCss from "../../design-system/tokens.css?raw";
import { PageHeader } from "../PageHeader";
import { Section, Specimen } from "./Section";
import { specimenBackdrops, specimenHero, specimenPosters } from "./specimens";

const tokens = parseTokens(tokensCss);
const byGroup = (group: string) => tokens.filter((t) => t.group === group);

const contents = [
  ["colour", "Colour"],
  ["typography", "Typography"],
  ["space", "Space, radius and elevation"],
  ["motion", "Motion"],
  ["buttons", "Buttons"],
  ["inputs", "Inputs"],
  ["profiles", "Profiles and menus"],
  ["artwork", "Artwork"],
  ["dialogs", "Dialogs"],
  ["navigation", "Navigation"],
  ["feedback", "Feedback"],
] as const;

const typeScale = [
  {
    token: "display-1",
    family: "font-display",
    className: "text-display-1",
    sample: "Living room",
  },
  {
    token: "display-2",
    family: "font-display",
    className: "text-display-2",
    sample: "Who is watching?",
  },
  {
    token: "display-3",
    family: "font-display",
    className: "text-display-3",
    sample: "Continue watching",
  },
  {
    token: "title-1",
    family: "font-sans",
    className: "text-title-1 font-semibold",
    sample: "Library settings",
  },
  {
    token: "title-2",
    family: "font-sans",
    className: "text-title-2 font-semibold",
    sample: "Storage locations",
  },
  {
    token: "title-3",
    family: "font-sans",
    className: "text-title-3 font-semibold",
    sample: "Season 2",
  },
  {
    token: "body-lg",
    family: "font-sans",
    className: "text-body-lg",
    sample: "Lead paragraphs and descriptions on detail pages.",
  },
  {
    token: "body",
    family: "font-sans",
    className: "text-body",
    sample: "Interface text, form fields, lists and tables.",
  },
  {
    token: "body-sm",
    family: "font-sans",
    className: "text-body-sm",
    sample: "Secondary lines, metadata and help text.",
  },
  {
    token: "caption",
    family: "font-sans",
    className: "text-caption",
    sample: "Captions, timestamps, field descriptions.",
  },
] as const;

const spacingSteps = [1, 2, 3, 4, 6, 8, 10, 12, 16, 24] as const;
const radii = byGroup("radius");
const shadows = ["shadow-1", "shadow-2", "shadow-3", "shadow-artwork"] as const;

/**
 * The design-system gallery. It is contributor documentation, written in English like docs/;
 * in other languages its title is translated and a line says the rest is in English.
 */
export function DesignSystemPage() {
  const { t, i18n } = useTranslation();
  usePageTitle(t("designSystem.pageTitle"));
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [pending, setPending] = useState(false);

  return (
    <>
      <PageHeader
        title={t("designSystem.pageTitle")}
        description={
          <>
            {i18n.language !== "en" && <p className="mb-3">{t("designSystem.englishOnly")}</p>}
            <p lang="en">
              Graphite surfaces, one amethyst accent and one typeface in two widths, so artwork
              carries the colour. Every value below comes from{" "}
              <code className="font-mono text-body text-fg">tokens.css</code>; the reference is{" "}
              <code className="font-mono text-body text-fg">docs/design/DESIGN_SYSTEM.md</code>.
            </p>
          </>
        }
      />
      <div lang="en">
        <nav aria-label="Gallery sections" className="mb-12">
          <ul className="flex flex-wrap gap-2">
            {contents.map(([id, label]) => (
              <li key={id}>
                <a
                  href={`#${id}`}
                  className="inline-flex h-8 items-center rounded-full bg-fill px-3.5 text-body-sm text-fg-muted ring-1 ring-line transition-colors duration-(--duration-fast) ring-inset hover:bg-fill-hover hover:text-fg"
                >
                  {label}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <Section
          id="colour"
          title="Colour"
          description="Surfaces are graphite with a trace of violet, and amethyst is the one accent: solid under white text for primary controls, light for links, icons and progress. Status colours are for meaning only; the five tones tell profiles apart."
        >
          <ul className="grid gap-x-10 sm:grid-cols-2 xl:grid-cols-3">
            {byGroup("color").map((token) => (
              <li key={token.name} className="flex items-center gap-3 border-b border-line py-2.5">
                <span
                  aria-hidden="true"
                  className="size-9 shrink-0 rounded-md ring-1 ring-line-strong ring-inset"
                  style={{ background: `var(${token.name})` }}
                />
                <span className="min-w-0">
                  <span className="block truncate font-mono text-caption text-fg">
                    {token.name.replace("--color-", "")}
                  </span>
                  <span className="block truncate font-mono text-caption text-fg-subtle">
                    {token.value}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        </Section>

        <Section
          id="typography"
          title="Typography"
          description="Mona Sans throughout: its wide cut for display titles, its normal width for everything you read and operate. Bundled with Studio, so no font service is contacted."
        >
          <ul className="flex flex-col divide-y divide-line">
            {typeScale.map((row) => (
              <li
                key={row.token}
                className="grid gap-2 py-5 md:grid-cols-[12rem_1fr] md:items-baseline"
              >
                <p className="font-mono text-caption text-fg-subtle">
                  {row.token}
                  <span className="block">
                    {row.family === "font-display" ? "Mona Sans, wide" : "Mona Sans"}
                  </span>
                </p>
                <p className={`${row.family} ${row.className} min-w-0 text-fg`}>{row.sample}</p>
              </li>
            ))}
          </ul>
        </Section>

        <Section
          id="space"
          title="Space, radius and elevation"
          description="A 4-pixel base unit, gutters that grow with the screen, small radii, and shadows only for layers that float."
        >
          <Specimen title="Spacing (multiples of --spacing)">
            <ul className="flex flex-col gap-2">
              {spacingSteps.map((step) => (
                <li key={step} className="flex items-center gap-4">
                  <span className="w-16 font-mono text-caption text-fg-subtle">
                    {step} · {step * 4}px
                  </span>
                  <span
                    className="h-3 rounded-xs bg-accent"
                    style={{ width: `calc(var(--spacing) * ${step})` }}
                  />
                </li>
              ))}
            </ul>
          </Specimen>
          <Specimen title="Radius">
            <ul className="flex flex-wrap gap-6">
              {radii.map((token) => (
                <li key={token.name} className="flex flex-col items-center gap-2">
                  <span
                    className="size-20 bg-surface-raised ring-1 ring-line-strong ring-inset"
                    style={{ borderRadius: `var(${token.name})` }}
                  />
                  <span className="font-mono text-caption text-fg-subtle">
                    {token.name.replace("--radius-", "")}
                  </span>
                </li>
              ))}
            </ul>
          </Specimen>
          <Specimen title="Elevation">
            <ul className="flex flex-wrap gap-8">
              {shadows.map((name) => (
                <li key={name} className="flex flex-col items-center gap-3">
                  <span
                    className="size-24 rounded-lg bg-surface-raised"
                    style={{ boxShadow: `var(--${name})` }}
                  />
                  <span className="font-mono text-caption text-fg-subtle">{name}</span>
                </li>
              ))}
            </ul>
          </Specimen>
        </Section>

        <Section
          id="motion"
          title="Motion"
          description="Short and purposeful: things enter with a decelerating curve and leave faster than they came. With reduced motion, durations drop to zero and nothing shimmers or slides."
        >
          <div className="grid gap-6 md:grid-cols-2">
            {[byGroup("duration"), byGroup("ease")].map((group) => (
              <table key={group[0]?.group} className="w-full text-left text-body-sm">
                <thead className="text-fg-subtle">
                  <tr>
                    <th scope="col" className="pb-2 font-medium">
                      Token
                    </th>
                    <th scope="col" className="pb-2 font-medium">
                      Value
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {group.map((token) => (
                    <tr key={token.name}>
                      <td className="py-2 font-mono text-caption text-fg">{token.name}</td>
                      <td className="py-2 font-mono text-caption text-fg-muted">{token.value}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ))}
          </div>
        </Section>

        <Section
          id="buttons"
          title="Buttons"
          description="One primary action per view. Pressed buttons settle slightly; keyboard focus always shows the ring."
        >
          <Specimen title="Variants">
            <div className="flex flex-wrap items-center gap-3">
              <Button variant="primary" icon={<Play aria-hidden="true" />}>
                Play
              </Button>
              <Button variant="secondary" icon={<Plus aria-hidden="true" />}>
                Watchlist
              </Button>
              <Button variant="ghost">Details</Button>
              <Button variant="danger" icon={<Trash2 aria-hidden="true" />}>
                Remove
              </Button>
            </div>
          </Specimen>
          <Specimen title="Sizes">
            <div className="flex flex-wrap items-center gap-3">
              <Button variant="secondary" size="sm">
                Small
              </Button>
              <Button variant="secondary" size="md">
                Medium
              </Button>
              <Button variant="secondary" size="lg">
                Large
              </Button>
            </div>
          </Specimen>
          <Specimen
            title="Icon buttons, link button and states"
            note="Icon buttons always carry an accessible name. Pending keeps the width and announces progress."
          >
            <div className="flex flex-wrap items-center gap-3">
              <IconButton aria-label="Add to favourites" icon={<Heart aria-hidden="true" />} />
              <IconButton
                aria-label="Settings"
                variant="secondary"
                icon={<Settings aria-hidden="true" />}
              />
              <LinkButton href="#buttons" variant="secondary">
                Link styled as a button
              </LinkButton>
              <Button
                variant="primary"
                isPending={pending}
                pendingLabel="Saving"
                onPress={() => {
                  setPending(true);
                  window.setTimeout(() => {
                    setPending(false);
                  }, 1600);
                }}
              >
                Save changes
              </Button>
              <Button variant="secondary" isDisabled>
                Disabled
              </Button>
            </div>
          </Specimen>
        </Section>

        <Section
          id="inputs"
          title="Inputs"
          description="Labels are always visible. Errors say what is wrong and how to fix it."
        >
          <div className="grid max-w-4xl gap-6 md:grid-cols-2">
            <TextField
              label="Server name"
              defaultValue="Living room"
              description="Shown on every device that connects."
            />
            <TextField label="Library path" placeholder="/srv/framehall/media/movies" />
            <TextField
              label="Administrator email"
              type="email"
              defaultValue="not-an-email"
              isInvalid
              errorMessage="Enter an email address, for example name@example.com."
            />
            <TextField label="Setup token" isDisabled defaultValue="Used" />
            <PasswordField
              label="Password"
              autoComplete="new-password"
              defaultValue="quiet lantern harbour"
              description="The eye button shows what was typed."
            />
            <PinField
              label="PIN"
              defaultValue="24"
              description="4 digits, checked as soon as the last one is in. Opens a profile, never signs in."
            />
            <SearchField
              label="Search the library"
              placeholder="Titles, people, collections"
              className="md:col-span-2"
            />
          </div>
          <div className="flex flex-wrap gap-x-10 gap-y-4">
            <Switch defaultSelected>Hardware transcoding</Switch>
            <Switch>Remote access</Switch>
            <Checkbox defaultSelected>Download subtitles</Checkbox>
            <Checkbox>Prefer original audio</Checkbox>
            <Checkbox isIndeterminate>All libraries</Checkbox>
          </div>
        </Section>

        <Section
          id="profiles"
          title="Profiles and menus"
          description="Profiles are recognised by name and tone. Menus hold actions, never navigation."
        >
          <Specimen
            title="Avatars"
            note="Initials on a tone derived from the name. Decorative: the name is always next to it. The lock marks a PIN."
          >
            <div className="flex flex-wrap items-end gap-6">
              <Avatar name="Anna Weber" size="xl" />
              <Avatar name="Kids" size="xl" locked />
              <Avatar name="Jonas" size="lg" />
              <Avatar name="Guest" size="md" />
              <Avatar name="Mila" size="sm" />
            </div>
          </Specimen>
          <Specimen
            title="Menu"
            note="Arrow keys move between items; Escape closes and returns focus."
          >
            <MenuTrigger>
              <Button variant="secondary" icon={<Avatar name="Anna Weber" size="sm" />}>
                Anna Weber
              </Button>
              <Menu aria-label="Account" placement="bottom start">
                <MenuItem id="switch" icon={<UsersRound aria-hidden="true" />}>
                  Switch profile
                </MenuItem>
                <MenuSeparator />
                <MenuItem id="sign-out" tone="danger" icon={<LogOut aria-hidden="true" />}>
                  Sign out
                </MenuItem>
              </Menu>
            </MenuTrigger>
          </Specimen>
        </Section>

        <Section
          id="artwork"
          title="Artwork"
          description="Posters, backdrops and heroes are the colour of FRAMEHALL. Artwork lifts on hover and focus; missing or broken images fall back to the title. The titles and images here are fictional specimens drawn for this gallery."
        >
          <Hero
            headingLevel={2}
            {...specimenHero}
            meta={<span>{specimenHero.meta}</span>}
            actions={
              <>
                <Button variant="primary" size="lg" icon={<Play aria-hidden="true" />}>
                  Play
                </Button>
                <Button variant="secondary" size="lg" icon={<Plus aria-hidden="true" />}>
                  Watchlist
                </Button>
              </>
            }
          />
          <Specimen title="Poster cards">
            <ul className="grid grid-cols-3 gap-x-4 gap-y-8 sm:grid-cols-4 lg:grid-cols-6 2xl:grid-cols-8">
              {specimenPosters.map((poster) => (
                <li key={poster.title}>
                  <PosterCard
                    href="#artwork"
                    title={poster.title}
                    subtitle={poster.subtitle}
                    imageSrc={poster.imageSrc}
                    {...("progress" in poster ? { progress: poster.progress } : {})}
                    badge={
                      "badge" in poster ? <Badge tone="neutral">{poster.badge}</Badge> : undefined
                    }
                  />
                </li>
              ))}
              <li>
                <PosterCard href="#artwork" title="No artwork yet" subtitle="Fallback" />
              </li>
              <li>
                <PosterCard
                  href="#artwork"
                  title="Broken image"
                  subtitle="Load error"
                  imageSrc="/missing-artwork.jpg"
                />
              </li>
            </ul>
          </Specimen>
          <Specimen title="Backdrop cards">
            <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {specimenBackdrops.map((backdrop) => (
                <li key={backdrop.title}>
                  <BackdropCard
                    href="#artwork"
                    title={backdrop.title}
                    meta={backdrop.meta}
                    imageSrc={backdrop.imageSrc}
                    {...("progress" in backdrop ? { progress: backdrop.progress } : {})}
                  />
                </li>
              ))}
            </ul>
          </Specimen>
          <Specimen
            title="Loading"
            note="Skeletons mirror the final layout so nothing jumps when content arrives."
          >
            <LoadingRegion
              label="Loading specimen posters"
              className="grid grid-cols-3 gap-4 sm:grid-cols-4 lg:grid-cols-6 2xl:grid-cols-8"
            >
              {Array.from({ length: 6 }, (_, i) => (
                <PosterCardSkeleton key={i} />
              ))}
            </LoadingRegion>
          </Specimen>
        </Section>

        <Section
          id="dialogs"
          title="Dialogs"
          description="Dialogs trap focus, close with Escape and give focus back to what opened them. On phones they rise from the bottom edge."
        >
          <div className="flex flex-wrap gap-3">
            <DialogTrigger>
              <Button variant="secondary">Edit library</Button>
              <Dialog
                title="Edit library"
                description="Changes apply to every profile on this server."
                footer={(close) => (
                  <>
                    <Button variant="secondary" onPress={close}>
                      Cancel
                    </Button>
                    <Button
                      variant="primary"
                      onPress={() => {
                        close();
                        toast.success(
                          "Specimen saved",
                          "Nothing was changed: this is the gallery.",
                        );
                      }}
                    >
                      Save
                    </Button>
                  </>
                )}
              >
                <div className="flex flex-col gap-5 pt-1">
                  <TextField label="Name" defaultValue="Movies" />
                  <Switch defaultSelected>Show in navigation</Switch>
                </div>
              </Dialog>
            </DialogTrigger>
            <Button
              variant="danger"
              onPress={() => {
                setConfirmOpen(true);
              }}
            >
              Remove library
            </Button>
            <ConfirmDialog
              isOpen={confirmOpen}
              onOpenChange={setConfirmOpen}
              title="Remove the library “Movies”?"
              confirmLabel="Remove library"
              tone="danger"
              onConfirm={() => {
                toast.show("Specimen only", "Nothing was removed.");
              }}
            >
              FRAMEHALL forgets the library and its metadata. Your media files stay untouched.
            </ConfirmDialog>
          </div>
        </Section>

        <Section
          id="navigation"
          title="Navigation"
          description="The current page is marked with the accent bar and announced as the current page. On tablets the sidebar becomes an icon rail with tooltips; on phones it opens as a sheet."
        >
          <div className="grid gap-8 sm:grid-cols-[16rem_auto] sm:items-start">
            <div className="rounded-lg bg-surface p-3 ring-1 ring-line ring-inset">
              <NavSection label="Specimen">
                <li>
                  <NavItem href="#navigation" label="Home" icon={<Play />} isCurrent />
                </li>
                <li>
                  <NavItem href="#navigation" label="Watchlist" icon={<Heart />} />
                </li>
                <li>
                  <NavItem href="#navigation" label="Settings" icon={<Settings />} />
                </li>
              </NavSection>
            </div>
            <div className="w-(--layout-rail) rounded-lg bg-surface py-3 ring-1 ring-line ring-inset">
              <NavSection label="Compact specimen" compact>
                <li>
                  <NavItem href="#navigation" label="Home" icon={<Play />} isCurrent compact />
                </li>
                <li>
                  <NavItem href="#navigation" label="Watchlist" icon={<Heart />} compact />
                </li>
                <li>
                  <NavItem href="#navigation" label="Settings" icon={<Settings />} compact />
                </li>
              </NavSection>
            </div>
          </div>
        </Section>

        <Section
          id="feedback"
          title="Feedback"
          description="Every screen designs its loading, empty and error states. Toasts confirm what happened; errors stay until dismissed."
        >
          <Specimen title="Toasts">
            <div className="flex flex-wrap gap-3">
              <Button
                variant="secondary"
                onPress={() =>
                  toast.show("Scan queued", "Movies will be scanned in the background.")
                }
              >
                Show info
              </Button>
              <Button variant="secondary" onPress={() => toast.success("Settings saved")}>
                Show success
              </Button>
              <Button
                variant="secondary"
                onPress={() =>
                  toast.error("Could not reach the server", "Check the connection and try again.")
                }
              >
                Show error
              </Button>
            </div>
          </Specimen>
          <div className="grid gap-6 lg:grid-cols-2">
            <ErrorState
              title="The library could not be loaded"
              description="The server did not answer in time."
              code="upstream_timeout"
              onRetry={() => toast.show("Specimen only", "Nothing was retried.")}
              headingLevel={3}
            />
            <EmptyState
              title="No libraries yet"
              description="Add a folder with movies or series to start building your cinema."
              action={
                <Button variant="primary" icon={<Plus aria-hidden="true" />}>
                  Add library
                </Button>
              }
              headingLevel={3}
            />
          </div>
          <Specimen title="Progress and labels">
            <div className="flex flex-wrap items-center gap-6">
              <span className="flex items-center gap-2 text-body-sm text-fg-muted">
                <Spinner label="Loading specimen" /> Loading
              </span>
              <div className="flex flex-wrap gap-2">
                <Badge>4K</Badge>
                <Badge tone="accent">HDR</Badge>
                <Badge tone="success">Online</Badge>
                <Badge tone="warning">Degraded</Badge>
                <Badge tone="danger">Offline</Badge>
                <Badge tone="info">Beta</Badge>
              </div>
              <div className="flex w-64 flex-col gap-2" aria-hidden="true">
                <Skeleton shape="text" className="w-full" />
                <Skeleton shape="text" className="w-2/3" />
              </div>
            </div>
          </Specimen>
        </Section>
      </div>
    </>
  );
}
