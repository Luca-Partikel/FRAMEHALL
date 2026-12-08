# FRAMEHALL for iPhone, iPad and Apple TV

Native SwiftUI apps for FRAMEHALL Core: one app for iPhone and iPad, and a separate
Apple TV app with its own ten-foot interface. Both share the `FramehallKit` package.

## What works today

- Connect to a server by address. HTTPS is the default; plain HTTP is accepted only for
  hosts on the local network (ADR-0015). A server whose certificate the system doesn't
  trust (for example Caddy's internal CA) is shown with its SHA-256 fingerprint; after
  the user confirms it, the root is used as an extra trust anchor for that server only.
  If that root changes later, the app stops and asks for the first eight characters of
  the new fingerprint before it shows it.
- Sign in, first-time password change, sign out, and signing other devices out.
- Profiles: choose a profile, enter its 4-digit PIN on the app's own keypad, unlock a
  locked profile with the account password. The Apple TV asks "Who's watching?" at every
  launch, unless the Apple TV user has their own profile.
- Home: a featured hero, then My List, Continue watching, Next up and what is new per
  library. Library browsing, item pages for films, series, seasons and episodes, My List.
- Search: films and series as covers before anything is typed, then titles, people, a
  year or decade, genres, and similar titles when the searched one isn't on the server.
- Apple TV Top Shelf: what the profile is watching, its next episodes and My List.
- Settings: profile, account, server and connection details, the intro sound, licences.
- Intro: the hall film with the FRAMEHALL mark and the start jingle. It can be skipped
  with a tap or any remote button, respects Reduce Motion, and the sound can be turned
  off in Settings. The jingle uses the ambient audio session, so the silent switch mutes it.
- English and German. The apps follow the device's language, or the language chosen for
  FRAMEHALL in the system Settings; German addresses people with "du" and uses the same
  words as Studio ("Bibliothek", "Meine Liste", "Folge"). Dates, lengths ("1 Std. 54 Min."), ratings
  and sizes are written the way the device's region writes them. Messages that Core
  writes itself, in English, are replaced by the app's own text in German.

## Waiting for Core

The app side of these is built and runs against the demo server (`-demo-core`).

| Feature | Needs |
|---|---|
| Posters, backgrounds and title logos; tagline, ratings, cast and crew with photos, provider links (iPhone and iPad), the providers' credits under About | Backend B11 metadata matching (`artwork`, `people`, `ratings`, `links`, `GET /about/attributions`) |
| Profile pictures in the profile hall, Settings and the profile menu; on iPhone and iPad a picture is chosen from photos and made into a square JPEG on the device, without the photo's place or other metadata | Backend profile pictures (`avatar` on profiles, `PUT` and `DELETE /profiles/{id}/avatar`) |
| Playback with AVPlayer, from where the profile stopped; a confirmed private root plays through a local proxy on 127.0.0.1 | Media M9 stream router |
| Offline downloads on iPhone and iPad (not on Apple TV, see ADR-0012) | Backend downloads API |
| People, genres and suggestions in search | Backend `GET /search` (the apps use `GET /items` until then) |
| Live updates | Events WebSocket on the app side (B6 is ready) |
| Apple TV sign-in with a code from the phone | Backend SE-9 device codes |

## Layout

```
apple/
  Framehall.xcworkspace     open this in Xcode
  Framehall.xcodeproj       targets FramehallApp, FramehallTV, FramehallTopShelf, UI tests
  Config/                   Base.xcconfig, Info.plist parts (ATS, launch screen)
  FramehallKit/             Swift package
    Sources/FramehallKit/   API client, auth, Keychain, server trust, models, app state
    Sources/FramehallUI/    Amethyst design system for SwiftUI, Mona Sans, intro
    Tests/                  Swift Testing, runs on macOS and Linux
  FramehallApp/             iPhone and iPad app
  FramehallTV/              Apple TV app
  FramehallTopShelf/        Apple TV Top Shelf extension (continue watching, next up, My List)
  Shared/                   assets, media and the string catalogs used by both apps
  FramehallAppUITests/      XCUITest: connect, sign in, PIN, sign out
  FramehallTVUITests/       XCUITest driven with the Siri Remote
```

The project uses folder references that Xcode keeps in sync: new files in these folders
join their target without editing the project.

Every text the apps show is in `Shared/Localizable.xcstrings`, English as the key and
German beside it; the Top Shelf extension has its own three in
`FramehallTopShelf/Localizable.xcstrings`, and the local-network prompt is in
`Shared/InfoPlist.xcstrings`. SwiftUI looks up literal texts in the app's catalog, also
from `FramehallUI`; text built in code uses `String(localized:)`, and `FramehallKit`, which
also builds on Linux, uses `Words.text`. New texts get a German entry in the same change.
UI tests pin English with `-AppleLanguages (en)`; `GermanTests` runs the app in German.

## Build and test

Requirements: Xcode 27.2 or later. The apps run on iOS, iPadOS and tvOS 26.0 or later.

Simulator builds need no signing. For a device, copy `Config/Local.xcconfig.example` to
`Config/Local.xcconfig` and set your own team; that file is ignored by git.

The Apple TV app uses two capabilities: user management, so each Apple TV user opens their
own profile, and an App Group (`group.` plus the bundle identifier) that it shares with the
Top Shelf extension. A team whose profiles can't carry them turns them off in
`Config/Local.xcconfig`; the example file shows how.

Top Shelf links are `framehall://item/<id>` (item page) and `framehall://play/<id>`. To try
one in the simulator: `xcrun simctl openurl booted framehall://item/<id>`. The simulator
may first ask whether to open FRAMEHALL; scripts that send links should expect that.

```sh
# Package tests (macOS, or Linux with Swift 6.3)
cd apple/FramehallKit && swift test

# Apps and UI tests
xcodebuild -workspace apple/Framehall.xcworkspace -scheme FramehallApp \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro' test
xcodebuild -workspace apple/Framehall.xcworkspace -scheme FramehallTV \
  -destination 'platform=tvOS Simulator,name=Apple TV 4K (3rd generation)' test
```

On Linux the package tests run in the official Swift image:

```sh
docker run --rm -v "$PWD":/src -w /src/apple/FramehallKit swift:6.3-noble swift test
```

The tests include contract checks against `core/openapi.json` (paths, methods, fields and
enums the apps use) and a check that the Swift design tokens match Studio's `tokens.css`.

### Demo server

Debug builds accept these launch arguments; the first two are set in the schemes but
switched off:

- `-demo-core` runs an in-process fake Core and stores nothing on the device. Any server
  address connects to it. Accounts: `anna` / `amethyst-hall-2026` (administrator, with
  the profiles Anna, Kids with PIN 2468 and Max with PIN 1357) and `ben` /
  `temporary-pass-42` (must change the password).
- `-skip-intro` starts without the intro.
- `-demo-signed-in` starts signed in to the demo server as `anna`.
- `-demo-pictures`, with `-demo-signed-in`, gives Anna and Max a picture.

Release builds ignore all of them.

## Security notes

- Tokens live in the Keychain (`AfterFirstUnlockThisDeviceOnly`, not synchronised, not
  in backups to other devices). Nothing else about the account is stored.
- The apps send the bearer token only to the server it belongs to and refresh it once
  for all concurrent requests. A reused refresh token signs the app out.
- App Transport Security allows plain HTTP only for local-network names and private,
  loopback, link-local and carrier-grade NAT addresses. `FramehallKit` refuses `http://`
  for every other host before a request is made.
- A confirmed certificate is stored with its server record and shown in Settings. If the
  server later presents certificates that don't lead to it, the app warns that the
  certificate changed and asks again.

## Brand assets

The icons, top-shelf images, hall image, intro films and jingle are the brand design
files as delivered. Mona Sans is included unmodified under the SIL Open Font License 1.1
(`FramehallKit/Sources/FramehallUI/Resources/Fonts/OFL.txt`).

## Continuous integration

`.github/workflows/ci-apple.yml` builds and tests `FramehallKit` on Linux for every change
under `apple/`, to `core/openapi.json` or to Studio's tokens. The apps and UI tests run on
the owner's Mac before each Apple pull request; a macOS runner job follows once a runner
image with Xcode 27.2 is available.
