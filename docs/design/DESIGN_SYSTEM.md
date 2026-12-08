# FRAMEHALL design system

Status: **implemented in Studio (WP-F2), 2026-12-08; reworked to the amethyst palette and
one typeface, 2026-12-08.** Source of truth for
values: [`studio/src/design-system/tokens.css`](../../studio/src/design-system/tokens.css).
A unit test fails when this document and the stylesheet disagree, and checks
the contrast of every text colour. The live gallery is the `/design-system`
route of Studio.

This document is for everyone who builds a FRAMEHALL interface: Studio on the
web and the native iOS, iPadOS and tvOS apps. The Apple apps use the same
token names and values (section 6).

## 1. Principles

1. **Artwork carries the colour.** Surfaces are graphite with a trace of violet,
   quiet enough that posters and backdrops read as they were made. The interface
   has one accent, amethyst: a deep solid tone under white text for primary
   controls, and a light tone for links, the current item, icons and progress.
   Amethyst is flat: never a gradient, a glow or a tint behind text.
2. **Made on purpose, not by default.** One typeface, Mona Sans, in two widths:
   its wide cut for display titles, its normal width for everything you read and
   operate. Hierarchy comes from size, weight and space, not from boxes, icons or
   colour. No decorative gradients: the only gradients are the scrims that keep
   text legible on artwork. Section 8 lists what FRAMEHALL never looks like.
3. **Calm motion.** Elements enter on a decelerating curve and leave faster.
   Nothing moves without a reason, and reduced motion turns movement off.
4. **Every state is designed.** Loading, empty, error, disabled, pending and
   focus states are part of a component, not an afterthought.
5. **Accessible by construction.** WCAG 2.2 AA contrast for all text tokens,
   visible keyboard focus everywhere, semantic roles from React Aria, touch
   targets of at least 44 px on touch screens.
6. **Honest interfaces.** A screen never shows data it does not have. Planned
   features are labelled as planned; unavailable data is shown as unavailable.

## 2. Tokens

Tokens inside Tailwind's `@theme` are also utilities: `--color-surface` is
`bg-surface`, `text-surface`, `ring-surface` and so on; `--radius-md` is
`rounded-md`; `--shadow-2` is `shadow-2`; `--ease-standard` is
`ease-standard`; `--text-title-2` is `text-title-2`. Tailwind's default
palette, type scale, radii, shadows and breakpoints are reset, so only these
tokens exist. Tokens outside `@theme` (durations, layout, layering, scrims)
are used with the variable syntax, for example `duration-(--duration-fast)`
or `px-(--layout-gutter)`.

Components never contain raw colour values, pixel sizes or durations.

### 2.1 Colour

All text colours reach 4.5:1 on every surface from `canvas` to
`surface-overlay`; the focus colour reaches 3:1 on every surface
(`tokens.test.ts`). Translucent fills and lines adapt to any surface or
artwork underneath.

#### Surfaces

| Token | Value | Use |
| --- | --- | --- |
| `--color-canvas` | `#0b0b0d` | Page background |
| `--color-surface` | `#121114` | Sidebar, state panels |
| `--color-surface-raised` | `#1a191c` | Inputs, artwork wells |
| `--color-surface-overlay` | `#232226` | Dialogs, toasts, menus |
| `--color-surface-inverse` | `#f2f1f5` | Tooltips (light on dark) |

#### Fills and lines

| Token | Value | Use |
| --- | --- | --- |
| `--color-fill` | `rgb(242 241 245 / 0.07)` | Secondary buttons, chips, quiet hover |
| `--color-fill-hover` | `rgb(242 241 245 / 0.12)` | Hover on fills |
| `--color-fill-pressed` | `rgb(242 241 245 / 0.16)` | Pressed fills, switch track |
| `--color-line` | `rgb(242 241 245 / 0.09)` | Hairline borders and dividers between rows |
| `--color-line-strong` | `rgb(242 241 245 / 0.18)` | Hover borders, checkbox outlines |
| `--color-scrim` | `rgb(6 6 8 / 0.74)` | Behind dialogs and sheets; progress track on artwork |

#### Text and icons

| Token | Value | Use |
| --- | --- | --- |
| `--color-fg` | `#f2f1f5` | Primary text and icons |
| `--color-fg-muted` | `#bebcc3` | Secondary text, descriptions |
| `--color-fg-subtle` | `#a2a0a8` | Tertiary text, placeholders, navigation group labels |
| `--color-fg-inverse` | `#17151a` | Text on the inverse surface |

#### Accent and focus

| Token | Value | Use |
| --- | --- | --- |
| `--color-accent` | `#c2a1f4` | Accent text, links, current-item icons, progress, the logo mark |
| `--color-accent-solid` | `#7c49b8` | Primary buttons, selected checkboxes and switches, text selection |
| `--color-accent-solid-hover` | `#8754c4` | Primary hover |
| `--color-accent-solid-pressed` | `#7040a7` | Primary pressed |
| `--color-accent-fg` | `#ffffff` | Text and icons on the solid accent |
| `--color-accent-subtle` | `rgb(124 73 184 / 0.24)` | Current navigation item, accent badges |
| `--color-focus` | `#d5bef9` | Keyboard focus ring |

#### Status

| Token | Value | Use |
| --- | --- | --- |
| `--color-danger` | `#f47b74` | Error text and icons |
| `--color-danger-subtle` | `rgb(244 123 116 / 0.14)` | Error backgrounds |
| `--color-danger-solid` | `#ac3031` | Destructive buttons |
| `--color-danger-solid-hover` | `#bd3d3b` | Destructive hover |
| `--color-success` | `#71d6a3` | Success text and icons |
| `--color-success-subtle` | `rgb(113 214 163 / 0.14)` | Success backgrounds |
| `--color-warning` | `#f2b966` | Warning text and icons |
| `--color-warning-subtle` | `rgb(242 185 102 / 0.14)` | Warning backgrounds |
| `--color-info` | `#8ebff3` | Informational text and icons |
| `--color-info-subtle` | `rgb(142 191 243 / 0.14)` | Informational backgrounds |

#### Profile tones

Five muted tones at one lightness tell profiles apart on avatars. They are
identity, never status, and white text reaches at least 7.9:1 on each.

| Token | Value | Use |
| --- | --- | --- |
| `--color-tone-1` | `#523c6a` | Violet |
| `--color-tone-2` | `#623754` | Mauve |
| `--color-tone-3` | `#394473` | Indigo |
| `--color-tone-4` | `#1a4f5e` | Teal |
| `--color-tone-5` | `#683834` | Clay |

### 2.2 Typography

Mona Sans is an SIL OFL 1.1 font bundled with Studio through Fontsource; no
font service is contacted. It is variable in weight (200–900) and width
(75–125). Display titles use width 125 (the `font-display` class sets it), the
logotype too; everything else uses width 100. There is no second typeface and
no italic display accent.

| Style | Family | Weight | Use |
| --- | --- | --- | --- |
| display-1 to display-3 | Mona Sans, width 125 | 640–650 | Hero titles, page titles, gallery section titles |
| title-1 to title-3 | Mona Sans | 600 | Screen, section, dialog and group titles |
| body-lg, body, body-sm | Mona Sans | 400, 500 for emphasis | Reading and interface text |
| caption | Mona Sans | 400, 600 for badges | Help text, timestamps, badges |

Labels are sentence case. Nothing is set in capitals with wide tracking.

Responsive titles step down a level per breakpoint: a hero uses display-3 on
phones, display-2 on tablets and display-1 on desktops.

#### Font families

| Token | Value | Use |
| --- | --- | --- |
| `--font-sans` | `"Mona Sans Variable", ui-sans-serif, system-ui, sans-serif` | Interface text (Mona Sans, variable weight and width) |
| `--font-display` | `"Mona Sans Variable", ui-sans-serif, system-ui, sans-serif` | Display titles (Mona Sans at width 125) |
| `--font-mono` | `ui-monospace, "SF Mono", Menlo, Consolas, monospace` | Codes, paths, token names |

#### Type scale

| Token | Value | Use |
| --- | --- | --- |
| `--text-display-1` | `4rem` | Hero titles and page titles on large screens |
| `--text-display-1--line-height` | `1` | Line height |
| `--text-display-1--letter-spacing` | `-0.035em` | Tracking |
| `--text-display-1--font-weight` | `650` | Weight |
| `--text-display-2` | `2.875rem` | Page titles on tablets and laptops, sign-in titles |
| `--text-display-2--line-height` | `1.04` | Line height |
| `--text-display-2--letter-spacing` | `-0.03em` | Tracking |
| `--text-display-2--font-weight` | `650` | Weight |
| `--text-display-3` | `2rem` | Page titles on phones, gallery section titles |
| `--text-display-3--line-height` | `1.08` | Line height |
| `--text-display-3--letter-spacing` | `-0.025em` | Tracking |
| `--text-display-3--font-weight` | `640` | Weight |
| `--text-title-1` | `1.75rem` | Screen titles in dense admin views |
| `--text-title-1--line-height` | `1.2` | Line height |
| `--text-title-1--letter-spacing` | `-0.015em` | Tracking |
| `--text-title-2` | `1.375rem` | Dialog titles |
| `--text-title-2--line-height` | `1.25` | Line height |
| `--text-title-2--letter-spacing` | `-0.01em` | Tracking |
| `--text-title-3` | `1.125rem` | Section titles inside a page, card titles on artwork |
| `--text-title-3--line-height` | `1.35` | Line height |
| `--text-body-lg` | `1.0625rem` | Lead paragraphs, descriptions |
| `--text-body-lg--line-height` | `1.55` | Line height |
| `--text-body` | `0.9375rem` | Default interface text |
| `--text-body--line-height` | `1.5` | Line height |
| `--text-body-sm` | `0.8125rem` | Secondary lines, metadata |
| `--text-body-sm--line-height` | `1.45` | Line height |
| `--text-caption` | `0.75rem` | Captions, field help, timestamps |
| `--text-caption--line-height` | `1.35` | Line height |

### 2.3 Space, radius and elevation

Spacing uses one base unit of 0.25rem (4 px at the default root size). Use
the steps 1, 2, 3, 4, 6, 8, 10, 12, 16 and 24 for layout; half steps (0.5,
1.5, 2.5, 3.5) only inside components. Radii are small (3 to 12 px) and
pills are only for chips, avatars and switches. Shadows belong to layers that
float above the page (menus, dialogs, sheets, toasts, tooltips) and to artwork;
buttons, rows and panels lie flat. `shadow-3` adds a hairline so dialogs
separate from the scrim.

#### Spacing

| Token | Value | Use |
| --- | --- | --- |
| `--spacing` | `0.25rem` | Base unit; `p-4` = 4 × 0.25rem = 1rem |

#### Radius

| Token | Value | Use |
| --- | --- | --- |
| `--radius-xs` | `0.1875rem` | Checkboxes, inline focus rings |
| `--radius-sm` | `0.25rem` | Small buttons, badges, tooltips |
| `--radius-md` | `0.375rem` | Buttons, inputs, navigation items, alerts |
| `--radius-lg` | `0.5rem` | Menus, toasts, state panels, profile tiles |
| `--radius-xl` | `0.75rem` | Dialogs, hero, large avatars |
| `--radius-artwork` | `0.375rem` | Posters and backdrops |
| `--radius-full` | `9999px` | Pills, switches, avatars |

#### Elevation

| Token | Value | Use |
| --- | --- | --- |
| `--shadow-1` | `0 1px 2px rgb(0 0 0 / 0.4)` | Small floating marks (the PIN badge on avatars, switch thumbs) |
| `--shadow-2` | `0 2px 6px rgb(0 0 0 / 0.3), 0 10px 24px -8px rgb(0 0 0 / 0.6)` | Popovers, tooltips |
| `--shadow-3` | `0 0 0 1px rgb(242 241 245 / 0.06), 0 28px 64px -16px rgb(0 0 0 / 0.8)` | Dialogs, sheets, toasts, menus |
| `--shadow-artwork` | `0 18px 40px -14px rgb(0 0 0 / 0.85)` | Artwork on hover and focus |

### 2.4 Motion

Durations become 0 ms with `prefers-reduced-motion: reduce`, and skeleton
shimmer and spinners only animate with `motion-safe`. Exits are shorter than
entries. Animations attach to React Aria's `data-entering` and `data-exiting`
states, so components unmount only after their exit animation.

#### Easing

| Token | Value | Use |
| --- | --- | --- |
| `--ease-standard` | `cubic-bezier(0.2, 0, 0, 1)` | Most transitions |
| `--ease-enter` | `cubic-bezier(0.05, 0.7, 0.1, 1)` | Elements entering (decelerate) |
| `--ease-exit` | `cubic-bezier(0.3, 0, 0.8, 0.15)` | Elements leaving (accelerate) |

#### Durations

| Token | Value | Use |
| --- | --- | --- |
| `--duration-instant` | `80ms` | Colour feedback |
| `--duration-fast` | `140ms` | Hover, press, exits |
| `--duration-base` | `220ms` | Small movements, card lift |
| `--duration-slow` | `360ms` | Dialogs, sheets, image fade-in |
| `--duration-cinematic` | `640ms` | Hero and page-level transitions (sparingly) |

#### Animations

| Token | Value | Use |
| --- | --- | --- |
| `--animate-fade-in` | `fh-fade-in var(--duration-base) var(--ease-enter)` | Overlays appearing |
| `--animate-fade-out` | `fh-fade-out var(--duration-fast) var(--ease-exit) forwards` | Overlays leaving |
| `--animate-dialog-in` | `fh-dialog-in var(--duration-slow) var(--ease-enter)` | Dialog entering |
| `--animate-dialog-out` | `fh-dialog-out var(--duration-fast) var(--ease-exit) forwards` | Dialog leaving |
| `--animate-sheet-in` | `fh-sheet-in var(--duration-slow) var(--ease-enter)` | Sheet sliding in |
| `--animate-sheet-out` | `fh-sheet-out var(--duration-base) var(--ease-exit) forwards` | Sheet sliding out |
| `--animate-toast-in` | `fh-toast-in var(--duration-slow) var(--ease-enter)` | Toast entering |
| `--animate-shimmer` | `fh-shimmer 1.6s linear infinite` | Skeleton shimmer (only without reduced motion) |
| `--animate-spin` | `fh-spin 0.9s linear infinite` | Spinner (only without reduced motion) |
| `--animate-intro-mark` | `fh-fade-in 900ms var(--ease-enter) 3.25s both` | Wordmark appearing with the whispered name in the intro (only without reduced motion) |

### 2.5 Artwork, layout and layering

#### Aspect ratios

| Token | Value | Use |
| --- | --- | --- |
| `--aspect-poster` | `2 / 3` | Posters |
| `--aspect-backdrop` | `16 / 9` | Backdrops, episode stills, hero |
| `--aspect-square` | `1 / 1` | Music covers, avatars |

#### Breakpoints

| Token | Value | Use |
| --- | --- | --- |
| `--breakpoint-sm` | `40rem` | Tablet layout starts (icon rail) |
| `--breakpoint-md` | `48rem` | Two-column forms |
| `--breakpoint-lg` | `64rem` | Desktop layout starts (sidebar) |
| `--breakpoint-xl` | `80rem` | Wide desktop |
| `--breakpoint-2xl` | `96rem` | Large screens, denser poster grids |
| `--breakpoint-3xl` | `120rem` | Ten-foot screens |

#### Focus

| Token | Value | Use |
| --- | --- | --- |
| `--focus-ring-width` | `2px` | Focus outline width |
| `--focus-ring-offset` | `2px` | Gap between element and ring |

#### Layout

| Token | Value | Use |
| --- | --- | --- |
| `--layout-gutter` | `1rem` | Page side padding (grows to 1.5, 2.5 and 3.5rem at sm, lg, 2xl) |
| `--layout-topbar` | `3.5rem` | Phone top bar height |
| `--layout-rail` | `5rem` | Tablet icon rail width |
| `--layout-sidebar` | `16rem` | Desktop sidebar width |
| `--layout-content-max` | `100rem` | Maximum content width |

#### Layering

| Token | Value | Use |
| --- | --- | --- |
| `--z-shell` | `30` | Sidebar, rail, top bar |
| `--z-overlay` | `40` | Dialogs and sheets |
| `--z-toast` | `50` | Toasts, skip link |
| `--z-intro` | `60` | The intro after sign-in, above everything |

#### Scrims

| Token | Value | Use |
| --- | --- | --- |
| `--scrim-bottom` | `linear-gradient( to top, rgb(11 11 13 / 0.94) 0%, rgb(11 11 13 / 0.6) 38%, rgb(11 11 13 / 0) 72% )` | Text over the lower part of artwork |
| `--scrim-start` | `linear-gradient( to right, rgb(11 11 13 / 0.92) 0%, rgb(11 11 13 / 0.55) 45%, rgb(11 11 13 / 0) 80% )` | Text over the start side of hero artwork |
| `--scrim-top` | `linear-gradient( to bottom, rgb(11 11 13 / 0.85) 0, rgb(11 11 13 / 0.6) 3.5rem, rgb(11 11 13 / 0) 8rem )` | The page header over the hall backdrop |

## 3. Components

Components live in `studio/src/design-system/` and wrap React Aria
Components, which provide keyboard interaction, focus management and screen
reader semantics. Every component has tests in the same folder, including an
axe check.

| Component | Purpose | States and behaviour |
| --- | --- | --- |
| `Button` | Actions. Variants: `primary` (one per view), `secondary`, `ghost` (toolbars, dense lists), `danger` (destructive). Sizes `sm`, `md`, `lg` | Hover, pressed (settles to 98 %), keyboard focus ring, disabled, pending (keeps its width, shows a spinner, announces `pendingLabel`, ignores presses) |
| `IconButton` | Icon-only actions | `aria-label` is required by its type |
| `LinkButton` | Navigation that looks like a button | Real link (`href`), client-side routing |
| `TextField` | Single-line input with label, description and error | Hover, focus, invalid (`aria-invalid`, error text linked as description), disabled; works with React Aria validation and with errors from Core; `verbatim` turns off capitalisation, correction and spell check (usernames, tokens) |
| `PasswordField` | Passwords | Show and hide toggle (`aria-pressed`), `autoComplete` `current-password` or `new-password` for password managers, same states as `TextField` |
| `PinField` | Profile PINs: exactly 4 digits | Four slots over one masked numeric input, so it reads as a single field; digits only, never a fifth slot; the active slot carries the focus ring, filled slots show a dot; `onComplete` fires on the fourth digit, so no button is needed; pending shows a spinner beside the slots and announces "Checking the PIN"; read-only while waiting keeps focus in the field |
| `SearchField` | Search input | Clear button and Escape clear the value; label may be visually hidden but is always present |
| `Switch` | Setting that applies immediately | Keyboard (Space), selected, disabled, focus ring on the track |
| `Checkbox` | Choice inside a form that is submitted | Selected, indeterminate, invalid, disabled |
| `CheckboxGroup` | Any number of options under one label (who may download) | Group role named by its label, description linked; each `Checkbox` has a `value` |
| `RadioGroup`, `Radio` | Exactly one choice under one label (role, age limit) | Radio group named by its label, description and error linked; each `Radio` can carry a one-line description that becomes part of its name; arrow keys move the choice |
| `Select`, `SelectItem` | One choice from a list too long for radios (language, destination, provider) | Button named by its value and label, description and error linked; opens a list box (arrow keys, type-ahead, Escape closes and returns focus); the chosen option carries a check mark |
| `FormAlert`, `FormNotice` | A problem or notice above a form's fields after a submit | `FormAlert` is `role="alert"` (`danger`, or `warning` when nothing failed but something needs the user) with an optional action; `FormNotice` is a neutral `status` |
| `Artwork` | Image frame for posters, backdrops, covers, hero backgrounds | Shimmer while loading, fade-in when loaded, titled fallback when missing or broken; images are decorative (`alt=""`) because cards name their content in text |
| `PosterCard` | 2:3 title card that links to a title | Lifts with `shadow-artwork` on hover and focus; optional badge and watch progress (read as "62% watched") |
| `BackdropCard` | 16:9 card for episodes, continue watching, collections | Title and metadata on a scrim, optional progress |
| `Hero` | Cinematic backdrop with display title, metadata, description and actions | Scrims from the start edge and the bottom keep text legible on any artwork |
| `WatchProgress` | Thin playback progress bar | Clamped to 0–100 %, text alternative included |
| `ProgressBar` | Determinate progress of a longer task (downloads) | Named by what progresses, reads its value text ("1.2 GB of 4 GB"); clamped; when the total is unknown, show a `Spinner` with the amount done instead (no pulsing bars) |
| `Badge` | Short status or quality label, sentence case | Tones `neutral`, `accent`, `success`, `warning`, `danger`, `info`; flat tint, no outline |
| `Dialog` / `DialogTrigger` | Modal tasks | Focus moves in and is trapped, Escape and the close button close it, focus returns to the trigger, outside click closes unless `isDismissable` is false; rises from the bottom edge on phones; title and description are its accessible name and description |
| `ConfirmDialog` | Confirmation that needs an explicit answer | `alertdialog` role, Cancel takes focus, no outside-click dismissal, `danger` tone for destructive actions |
| `Sheet` | Panel from the start edge (phone navigation, filters) | Same focus behaviour as dialogs |
| `NavItem`, `NavSection` | Sidebar, rail and sheet navigation | Current page: amethyst-tinted background, amethyst icon, semibold label and `aria-current="page"`; compact mode shows icons with tooltips and keeps the label as accessible name |
| `TabNav` | Pages of one section as a row of links (Sources: Find, Downloads, Subscriptions, Providers) | Navigation landmark named by the section; real links, so address, history and new tabs work; current page `aria-current="page"` with an amethyst underline; scrolls sideways on narrow screens instead of wrapping |
| `Tooltip` | Supplementary hint | Never the only name of a control |
| `MenuTrigger`, `Menu`, `MenuItem`, `MenuSeparator` | A short list of actions (account menu) | Arrow keys move, Enter or Space runs an item, Escape closes and returns focus to the trigger; `danger` tone for actions that end something; menus hold actions, never navigation |
| `Avatar` | A profile's initials on a toned tile (`sm`, `md`, `lg`, `xl`) | One of the five profile tones, derived from the name, so a profile keeps its colour everywhere; optional lock badge for a PIN; `picture` shows the profile picture instead (cached by its versioned URL) and falls back to the initials when it can't load; decorative, the name is always shown or announced next to it |
| `Skeleton`, `PosterCardSkeleton`, `LoadingRegion` | Loading placeholders | Skeletons are hidden from assistive technology; the region announces what is loading once and sets `aria-busy` |
| `Spinner` | Short waits | Indeterminate progress bar with a label |
| `ErrorState` | Something failed | Left-aligned: icon beside the title, human explanation, problem `code` from Core for support, retry action (pending while `retrying`), optional `role="alert"` for errors that appear after an action |
| `EmptyState` | Nothing to show yet | Says why and offers the next step |
| `ToastRegion`, `toast` | Confirmation of what happened | Landmark region (F6), at most three visible, 6 s timeout, errors stay until dismissed |
| `Wordmark` | FRAMEHALL mark and logotype | Decorative; pair with a text alternative |

### Using them

- One `primary` button per view. Destructive actions use `danger` and a
  `ConfirmDialog` that names what happens to the user's files (FRAMEHALL never
  deletes media without explicit authorisation).
- API errors: show the problem `detail` or a message mapped from the stable
  `code`, never raw responses or stack traces. Show the `code` in
  `ErrorState` so users can report it.
- Loading: use skeletons that match the final layout for content, a spinner
  or a pending button for short actions.
- Re-checks never replace an answer with a skeleton: an error stays on screen
  (with a pending retry button) while Studio checks again, and old data stays
  on screen, marked as out of date, when a re-check fails.
- Every screen designs loading, empty and error states before it is reviewed.
- Screens before the shell (setup, sign-in, password change, profile choice)
  share one layout: wordmark with where you are ("Signed in as anna", "step 1
  of 2") on the right, a wide display title beside the form on large screens
  and above it on small ones, no card around the form, the server's name in
  the footer. Errors that belong to a field (from Core's `errors` or a known
  `code`) appear on that field; everything else appears above the form and is
  announced. A wrong password or PIN empties its field. Something that still
  needs the user but is not a failed submit (sign-out did not reach the
  server) uses the warning tone, with its fix as a button inside the alert.

## 4. Focus and keyboard

- The focus ring is a 2 px `--color-focus` outline with a 2 px offset. It
  appears for keyboard focus only (React Aria's `data-focus-visible`, native
  `:focus-visible`); mouse and touch presses do not show it.
- Cards draw the ring around their artwork (`focus-ring-target`), not around
  the text below it.
- Inputs show focus with a 2 px ring on any focus, because typing needs to
  know where the caret is.
- The shell provides a "Skip to content" link, labelled landmarks
  (`Main` navigation, `main`), and moves focus to the main region after each
  client-side navigation so screen readers announce the new page.
- Dialogs and sheets trap focus and restore it on close. Toasts are a landmark
  reachable with F6.

## 5. Responsive behaviour

| Class | Width | Shell | Content |
| --- | --- | --- | --- |
| Phone | < 40rem (640 px) | Top bar with a navigation sheet | Gutter 1rem; posters 3 per row; dialogs rise from the bottom; touch targets ≥ 44 px |
| Tablet | 40–64rem | Icon rail (5rem) with tooltips | Gutter 1.5rem; posters 4 per row |
| Desktop | ≥ 64rem (1024 px) | Sidebar (16rem) with labels | Gutter 2.5rem; posters 6 per row |
| Large | ≥ 96rem (1536 px) | Sidebar | Gutter 3.5rem; posters 8 per row; content up to 100rem wide |
| Ten-foot | ≥ 120rem (1920 px) | Sidebar | Same as large; the native tvOS app is the primary TV experience |

Touch screens (`pointer: coarse`) get at least 44 px high buttons and
navigation items regardless of width. Playwright checks the shell and gallery
at 1440 × 900, 820 × 1180 and a 412 px phone viewport, including horizontal
overflow, keyboard focus and axe.

## 6. Native apps (iOS, iPadOS, tvOS)

The Apple apps adopt the same tokens by name: colours as named colour assets
(`canvas`, `surface`, `fg`, `accent` …) with the values above, the type styles
mapped to the same sizes (display styles use Mona Sans at width 125, or SF Pro
Expanded where Mona Sans is not bundled), the same radii and the same motion curves.
Platform conventions win where they matter: system navigation, Dynamic Type,
and on tvOS the focus engine. Guidance for FRAMEHALL TV:

- Focus is shown by scale (1.08) and `shadow-artwork`, plus the amethyst ring on
  controls that do not scale.
- Keep text and controls inside the title-safe area (60 px top and bottom,
  80 px sides at 1920 × 1080).
- Use display-1 or larger for hero titles; never put body-sm text on artwork.

## 7. Changing the design system

1. Change `tokens.css` and this document in the same pull request; the token
   tests fail otherwise.
2. Add or change components in `studio/src/design-system/` with tests and an
   axe check, and show them in the gallery.
3. Attach screenshots of the gallery at desktop and phone widths.

## 8. What FRAMEHALL never looks like

Interfaces assembled from defaults look alike. These patterns are the usual
signs, so FRAMEHALL does not use them. A review rejects them like a contrast
failure.

| Never | Instead |
| --- | --- |
| Purple-to-blue (or any) gradients on backgrounds, buttons or text; gradient text | Flat amethyst on graphite; gradients only as scrims on artwork |
| Glows, coloured shadows, aurora blobs, glass panels (`backdrop-filter: blur`) | Solid surfaces; shadows only under floating layers |
| Tailwind's default indigo and violet (indigo-500, violet-600, `#7c3aed` and kin), neon purple | One amethyst picked for this product, redder and deeper than the defaults, used sparingly |
| A display serif or an italic serif word in a sans headline | Mona Sans in two widths |
| Small uppercase labels with wide tracking above every heading ("eyebrows") | Sentence case; context in the header or the description |
| An icon in a rounded tile above every heading; emoji as icons | Icons only where they carry meaning, beside text, from one set (Lucide) |
| Everything in cards, cards inside cards, rows of three identical cards | Rows and hairlines; a box only for something that floats or stands alone |
| A coloured stripe on one side of cards or navigation items | A tinted background for the current item |
| Centred everything | Left-aligned text; centring only for a single short message |
| Looping pulses, bounces and decorative motion | Motion that answers an action; nothing loops except loading indicators |
| Status dots without a stated meaning; status colours used as decoration | A dot only next to the words it repeats; status colours for status |
| Filler copy ("Welcome to your dashboard", "Build faster. Ship smarter.", "Coming soon") | Specific words: what this server is, what works, what does not exist yet |
| Stat banners and hero metrics with nothing behind them | Numbers only where they come from live data |
| Every button primary | One primary action per view |

## 9. Brand imagery, intro and start sound

The brand files live in `studio/src/assets/brand/` (imported, so Vite fingerprints
them) and the icons in `studio/public/`. They are the only photography in the
interface outside of media artwork.

| Element | Where | Rules |
| --- | --- | --- |
| The hall (`hall-*.avif`, `.webp`; 960, 1600 and 2560 px wide) | Behind setup, sign-in and the password change (`AuthLayout`), never behind the app shell. The profile hall uses the intro's last frame instead (section 10) | From 64rem: fills the page, content on the dark left side with `--scrim-start`. Below: a band at the top that fades into the canvas. `--scrim-top` keeps the header readable. Decorative (`alt=""`) |
| The intro (`intro-landscape-1280x720`, `intro-portrait-720x1280`; WebM VP9 and MP4 H.264, 3.9 s, no audio) | Once after a successful sign-in or first-run setup that goes straight into Studio (a password change comes first), above everything (`--z-intro`). A session that chooses a profile next plays it in the profile hall instead (section 10) | Starts muted with the video, holds the last frame for 1.4 s, then fades out. "Skip intro" (focused) and Escape end it at once. The page behind is `inert`. With reduced motion: the last frame as a still image for 4.5 s, no video |
| The wordmark in the intro | Bottom left, `Wordmark size="lg"` | Fades in from 3.25 s to 4.15 s of the video (`--animate-intro-mark`), with the whispered name |
| The start sound (`jingle.mp3`, 7.5 s) | With the intro, or alone when the intro is off | Played through Web Audio, unlocked in the sign-in or setup submit (browsers need a user gesture). Starts with the video; skipping fades it out over 0.3 s; otherwise it plays on as Studio appears |

Both the intro and the start sound are on by default and can be turned off in
the account menu ("After sign-in on this device"). The choice is stored in this
browser (`localStorage`), not in the account. Tests turn both off unless they
cover them.

## 10. Profile hall

"Who is watching?" is a scene, not a form: the hall from the intro, with the
profiles coming out of its lit doorway. The approved motion spec is the source
(`design/profile-transition/README.md` in the project files); Studio's code is
`studio/src/pages/auth/hall/` (`scene.ts` holds every time, curve and size).

The idea: the logo's frame corners fly onto the doorway, the profiles come out of
it, and the corners stay as the current profile's frame. Choosing a profile opens
its door to the full screen.

| Element | Rules |
| --- | --- |
| The hall | The intro's last frame (`poster-*.webp`), aspect-filled, pushed in 1.12 around the doorway, under a canvas scrim at 0.9 (an artwork scrim). The doorway's light goes out (`#141217` at 0.94) as the profiles leave it |
| Profiles | Tone tiles (`tone-1..5`, the same tone as the profile's avatar) with one initial in the display face at 40 % of the tile height. Wide screens: 250 × 340 at 1920 × 1080, scaled with the screen. Tall screens: two columns. Name below in `fg-muted` (`fg` for the current one), a Lucide `lock` after it for a PIN, "Current profile" in `accent` or "Locked" in `warning` under it |
| The frame | Four corners in `accent`, round caps, 32 px arms and 4 px strokes at the reference size. Follows keyboard focus and the pointer, gliding in 260 ms. It is the focus indicator of the profiles; everything else keeps the focus ring |
| Heading | "Who is watching?" in the display face (650, wdth 125), 72 px at 1920 × 1080, never under 40 px (32 px on tall screens) |
| Intro in the hall | After a sign-in with the intro on, when no profile is active yet. The video and start sound start together; the lockup (mark, wordmark, tagline) appears with the whispered name; at 5 s the corners leave the mark. Any key, click or tap, and "Skip intro" (focused), jump to that moment and fade the sound out |
| Without the intro | The hall starts pushed in and dimmed; the profiles still leave the doorway. This is the switch-profile view too |
| Opening | The others fade out (140 ms), the chosen tile grows to the screen (640 ms, `cubic-bezier(0.65, 0, 0.35, 1)`) and turns to canvas, the corners grow to the screen edge and fade. Studio then fades in from the canvas (480 ms). With one profile and no PIN, its doorway opens by itself at the end of the intro |
| Reduced motion | No flight, push or glide: the intro shows its still image, then the picker cross-fades in over 360 ms with the frame on the current profile. Choosing navigates at once |

Keyboard: the arrow keys move between profiles in rows and columns, Enter or Space
opens one, Tab reaches "Keep the current profile" and "Sign out". The current
profile takes focus when the profiles arrive, unless something else has it. The
tiles are named "Anna", "Kids, PIN protected", "Anna, current profile" or
"Kids, locked"; the frame, the hall and the lockup are decorative.

PIN: choosing a protected profile keeps the frame on it and opens the PIN entry
beside it (right of it, or left near the screen edge; on tall screens in the other
column of its row). Whatever the entry covers fades out, the other profiles and
the actions step back to 0.3 and are `inert` (220 ms). The entry is a form named
"Enter the PIN for Kids": the `PinField` takes focus and the PIN is checked as
soon as its fourth digit is in, without a button (PINs are exactly 4 digits).
Enter with fewer digits says "Enter all 4 digits."; a wrong PIN empties the
slots and keeps focus in them. "Cancel" or Escape closes the entry and focus
returns to the profile. After the right PIN the door opens as above. A locked profile asks for the account password in the same place.

## 11. Languages

Studio speaks English and German; the Apple apps use the same words
(`docs/design/GLOSSARY.md`).

- Every word on screen, announced or in a page title comes from the catalogs in
  `studio/src/i18n/locales/`. German addresses people with "du".
- Sentence case and the same tone in both languages. German runs about a third
  longer: layouts wrap rather than truncate, buttons size to their label, and
  every German screen is tested for overflow at phone, tablet and desktop size.
- Times, dates and numbers come from `Intl` in the language's locale (20:15 and
  62 % in German).
- Languages are offered under their own names ("English", "Deutsch") and marked
  with `lang`, as is the page (`<html lang>`). The choice sits in the account menu
  and, before sign-in, in the footer of the sign-in screens.
- German typography: „…“ quotes and the ellipsis character (…).
