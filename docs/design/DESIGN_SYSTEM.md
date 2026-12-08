# FRAMEHALL design system

Status: **implemented in Studio (WP-F2), 2026-12-08.** Source of truth for
values: [`studio/src/design-system/tokens.css`](../../studio/src/design-system/tokens.css).
A unit test fails when this document and the stylesheet disagree, and checks
the contrast of every text colour. The live gallery is the `/design-system`
route of Studio.

This document is for everyone who builds a FRAMEHALL interface: Studio on the
web and the native iOS, iPadOS and tvOS apps. The Apple apps use the same
token names and values (section 6).

## 1. Principles

1. **Artwork carries the colour.** Surfaces are near-black and neutral so that
   posters and backdrops read as they were made. The interface has one accent,
   a warm "projector light", used for the primary action, the current item and
   progress.
2. **Cinematic, not decorative.** Titles that set the mood use a display serif;
   everything you read and operate uses a clear sans. No decorative gradients:
   the only gradients are the scrims that keep text legible on artwork.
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
| `--color-canvas` | `#0a0a0c` | Page background |
| `--color-surface` | `#111114` | Sidebar, cards, panels |
| `--color-surface-raised` | `#18181c` | Inputs, nested cards, artwork wells |
| `--color-surface-overlay` | `#1f1f24` | Dialogs, toasts, popovers |
| `--color-surface-inverse` | `#f3efe6` | Tooltips (light on dark) |

#### Fills and lines

| Token | Value | Use |
| --- | --- | --- |
| `--color-fill` | `rgb(243 239 230 / 0.07)` | Secondary buttons, chips, quiet hover |
| `--color-fill-hover` | `rgb(243 239 230 / 0.12)` | Hover on fills, current navigation item |
| `--color-fill-pressed` | `rgb(243 239 230 / 0.16)` | Pressed fills, switch track |
| `--color-line` | `rgb(243 239 230 / 0.09)` | Hairline borders and dividers |
| `--color-line-strong` | `rgb(243 239 230 / 0.18)` | Hover borders, checkbox outlines |
| `--color-scrim` | `rgb(5 5 7 / 0.74)` | Behind dialogs and sheets; progress track on artwork |

#### Text and icons

| Token | Value | Use |
| --- | --- | --- |
| `--color-fg` | `#f3efe6` | Primary text and icons |
| `--color-fg-muted` | `#aaa59c` | Secondary text, descriptions |
| `--color-fg-subtle` | `#928e86` | Tertiary text, placeholders, section labels |
| `--color-fg-inverse` | `#121215` | Text on the inverse surface |

#### Accent and focus

| Token | Value | Use |
| --- | --- | --- |
| `--color-accent` | `#d9bd8c` | Primary actions, current item, progress |
| `--color-accent-hover` | `#e6cfa6` | Primary hover |
| `--color-accent-pressed` | `#c9a971` | Primary pressed |
| `--color-accent-fg` | `#1a150c` | Text and icons on accent |
| `--color-accent-subtle` | `rgb(217 189 140 / 0.14)` | Accent-tinted backgrounds |
| `--color-focus` | `#f0d7a6` | Keyboard focus ring |

#### Status

| Token | Value | Use |
| --- | --- | --- |
| `--color-danger` | `#f07a72` | Error text and icons |
| `--color-danger-subtle` | `rgb(240 122 114 / 0.14)` | Error backgrounds |
| `--color-danger-solid` | `#b8322f` | Destructive buttons |
| `--color-danger-solid-hover` | `#c23834` | Destructive hover |
| `--color-success` | `#6fd3a0` | Success text and icons |
| `--color-success-subtle` | `rgb(111 211 160 / 0.14)` | Success backgrounds |
| `--color-warning` | `#efb45f` | Warning text and icons |
| `--color-warning-subtle` | `rgb(239 180 95 / 0.14)` | Warning backgrounds |
| `--color-info` | `#8db8f2` | Informational text and icons |
| `--color-info-subtle` | `rgb(141 184 242 / 0.14)` | Informational backgrounds |

### 2.2 Typography

Instrument Serif (display) and Mona Sans (interface) are SIL OFL 1.1 fonts
bundled with Studio through Fontsource; no font service is contacted. Mona
Sans is variable in weight (200–900) and width (75–125): the logotype uses
width 125, the `eyebrow` style 112.

| Style | Family | Weight | Use |
| --- | --- | --- | --- |
| display-1 to display-3 | Instrument Serif | 400 | Hero titles, page titles, gallery section titles |
| title-1 to title-3 | Mona Sans | 600 | Screen, card, dialog and group titles |
| body-lg, body, body-sm | Mona Sans | 400, 500 for emphasis | Reading and interface text |
| caption | Mona Sans | 400 | Help text, timestamps |
| eyebrow | Mona Sans, width 112, uppercase | 600 | Section labels and badges |

Responsive titles step down a level per breakpoint: a hero uses display-3 on
phones, display-2 on tablets and display-1 on desktops.

#### Font families

| Token | Value | Use |
| --- | --- | --- |
| `--font-sans` | `"Mona Sans Variable", ui-sans-serif, system-ui, sans-serif` | Interface text (Mona Sans, variable weight and width) |
| `--font-display` | `"Instrument Serif", ui-serif, Georgia, serif` | Display titles (Instrument Serif) |
| `--font-mono` | `ui-monospace, "SF Mono", Menlo, Consolas, monospace` | Codes, paths, token names |

#### Type scale

| Token | Value | Use |
| --- | --- | --- |
| `--text-display-1` | `4.5rem` | Hero titles on large screens |
| `--text-display-1--line-height` | `1` | Line height |
| `--text-display-1--letter-spacing` | `-0.01em` | Tracking |
| `--text-display-2` | `3.25rem` | Hero titles on tablets, page titles on desktop |
| `--text-display-2--line-height` | `1.05` | Line height |
| `--text-display-2--letter-spacing` | `-0.005em` | Tracking |
| `--text-display-3` | `2.25rem` | Page and section titles |
| `--text-display-3--line-height` | `1.1` | Line height |
| `--text-title-1` | `1.75rem` | Screen titles in dense admin views |
| `--text-title-1--line-height` | `1.2` | Line height |
| `--text-title-1--letter-spacing` | `-0.01em` | Tracking |
| `--text-title-2` | `1.375rem` | Card and dialog titles |
| `--text-title-2--line-height` | `1.25` | Line height |
| `--text-title-2--letter-spacing` | `-0.005em` | Tracking |
| `--text-title-3` | `1.125rem` | Group titles, card titles on artwork |
| `--text-title-3--line-height` | `1.35` | Line height |
| `--text-body-lg` | `1.0625rem` | Lead paragraphs, descriptions |
| `--text-body-lg--line-height` | `1.55` | Line height |
| `--text-body` | `0.9375rem` | Default interface text |
| `--text-body--line-height` | `1.5` | Line height |
| `--text-body-sm` | `0.8125rem` | Secondary lines, metadata |
| `--text-body-sm--line-height` | `1.45` | Line height |
| `--text-caption` | `0.75rem` | Captions, field help, timestamps |
| `--text-caption--line-height` | `1.35` | Line height |
| `--text-eyebrow` | `0.6875rem` | Uppercase section labels (`eyebrow` utility) |
| `--text-eyebrow--line-height` | `1.2` | Line height |
| `--text-eyebrow--letter-spacing` | `0.16em` | Tracking |

### 2.3 Space, radius and elevation

Spacing uses one base unit of 0.25rem (4 px at the default root size). Use
the steps 1, 2, 3, 4, 6, 8, 10, 12, 16 and 24 for layout; half steps (0.5,
1.5, 2.5, 3.5) only inside components. Shadows on near-black surfaces are
deep and soft; `shadow-3` adds a hairline so dialogs separate from the scrim.

#### Spacing

| Token | Value | Use |
| --- | --- | --- |
| `--spacing` | `0.25rem` | Base unit; `p-4` = 4 × 0.25rem = 1rem |

#### Radius

| Token | Value | Use |
| --- | --- | --- |
| `--radius-xs` | `0.25rem` | Badges, checkboxes |
| `--radius-sm` | `0.375rem` | Small buttons, tooltips |
| `--radius-md` | `0.625rem` | Buttons, inputs, navigation items |
| `--radius-lg` | `0.875rem` | Cards, toasts, state panels |
| `--radius-xl` | `1.25rem` | Dialogs, hero |
| `--radius-artwork` | `0.5rem` | Posters and backdrops |
| `--radius-full` | `9999px` | Pills, switches, avatars |

#### Elevation

| Token | Value | Use |
| --- | --- | --- |
| `--shadow-1` | `0 1px 2px rgb(0 0 0 / 0.4)` | Resting buttons |
| `--shadow-2` | `0 2px 6px rgb(0 0 0 / 0.3), 0 10px 24px -8px rgb(0 0 0 / 0.6)` | Popovers, tooltips |
| `--shadow-3` | `0 0 0 1px rgb(243 239 230 / 0.06), 0 28px 64px -16px rgb(0 0 0 / 0.8)` | Dialogs, sheets, toasts |
| `--shadow-artwork` | `0 18px 40px -14px rgb(0 0 0 / 0.85)` | Artwork on hover and focus |
| `--inset-shadow-highlight` | `inset 0 1px 0 rgb(243 239 230 / 0.06)` | Top-edge highlight on filled buttons |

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
| `--animate-pulse-ring` | `fh-pulse-ring 2.4s var(--ease-standard) infinite` | Live "online" indicator (only without reduced motion) |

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

#### Scrims

| Token | Value | Use |
| --- | --- | --- |
| `--scrim-bottom` | `linear-gradient( to top, rgb(10 10 12 / 0.94) 0%, rgb(10 10 12 / 0.6) 38%, rgb(10 10 12 / 0) 72% )` | Text over the lower part of artwork |
| `--scrim-start` | `linear-gradient( to right, rgb(10 10 12 / 0.92) 0%, rgb(10 10 12 / 0.55) 45%, rgb(10 10 12 / 0) 80% )` | Text over the start side of hero artwork |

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
| `SearchField` | Search input | Clear button and Escape clear the value; label may be visually hidden but is always present |
| `Switch` | Setting that applies immediately | Keyboard (Space), selected, disabled, focus ring on the track |
| `Checkbox` | Choice inside a form that is submitted | Selected, indeterminate, invalid, disabled |
| `Artwork` | Image frame for posters, backdrops, covers, hero backgrounds | Shimmer while loading, fade-in when loaded, titled fallback when missing or broken; images are decorative (`alt=""`) because cards name their content in text |
| `PosterCard` | 2:3 title card that links to a title | Lifts with `shadow-artwork` on hover and focus; optional badge and watch progress (read as "62% watched") |
| `BackdropCard` | 16:9 card for episodes, continue watching, collections | Title and metadata on a scrim, optional progress |
| `Hero` | Cinematic backdrop with display title, metadata, description and actions | Scrims from the start edge and the bottom keep text legible on any artwork |
| `WatchProgress` | Thin playback progress bar | Clamped to 0–100 %, text alternative included |
| `Badge` | Short status or quality label | Tones `neutral`, `accent`, `success`, `warning`, `danger`, `info` |
| `Dialog` / `DialogTrigger` | Modal tasks | Focus moves in and is trapped, Escape and the close button close it, focus returns to the trigger, outside click closes unless `isDismissable` is false; rises from the bottom edge on phones; title and description are its accessible name and description |
| `ConfirmDialog` | Confirmation that needs an explicit answer | `alertdialog` role, Cancel takes focus, no outside-click dismissal, `danger` tone for destructive actions |
| `Sheet` | Panel from the start edge (phone navigation, filters) | Same focus behaviour as dialogs |
| `NavItem`, `NavSection` | Sidebar, rail and sheet navigation | Current page marked with the accent bar and `aria-current="page"`; compact mode shows icons with tooltips and keeps the label as accessible name |
| `Tooltip` | Supplementary hint | Never the only name of a control |
| `MenuTrigger`, `Menu`, `MenuItem`, `MenuSeparator` | A short list of actions (account menu) | Arrow keys move, Enter or Space runs an item, Escape closes and returns focus to the trigger; `danger` tone for actions that end something; menus hold actions, never navigation |
| `Avatar` | A profile's initials on a tinted tile (`sm`, `md`, `lg`, `xl`) | Tone derived from the name, so a profile keeps its colour everywhere; optional lock badge for a PIN; decorative, the name is always shown or announced next to it |
| `Skeleton`, `PosterCardSkeleton`, `LoadingRegion` | Loading placeholders | Skeletons are hidden from assistive technology; the region announces what is loading once and sets `aria-busy` |
| `Spinner` | Short waits | Indeterminate progress bar with a label |
| `ErrorState` | Something failed | Human explanation, problem `code` from Core for support, retry action (pending while `retrying`), optional `role="alert"` for errors that appear after an action |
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
  share one layout: wordmark, serif title, one card, the server's name in the
  footer. Errors that belong to a field (from Core's `errors` or a known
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
mapped to the same sizes (display styles may use the system serif if
Instrument Serif is not bundled), the same radii and the same motion curves.
Platform conventions win where they matter: system navigation, Dynamic Type,
and on tvOS the focus engine. Guidance for FRAMEHALL TV:

- Focus is shown by scale (1.08) and `shadow-artwork`, plus the accent ring on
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
