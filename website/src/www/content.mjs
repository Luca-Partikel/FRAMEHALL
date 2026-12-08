// Text of framehall.de in German (the default, at /) and English (at /en/).
// German addresses the reader with "du" and uses Studio's words (docs/design/GLOSSARY.md):
// Bibliothek, Meine Liste, Folge, Profil.
//
// Everything here describes what main can do today. Planned work is labelled as planned.

export const de = {
  lang: "de",
  path: "",
  title: "FRAMEHALL – Dein persönliches Kino",
  description:
    "FRAMEHALL ist eine freie Medienplattform für deinen eigenen Server: Filme und Serien, Profile für die ganze Familie, im Browser und auf iPhone, iPad und Apple TV. Open Source, ohne Konto, Abo oder Werbung.",
  skip: "Zum Inhalt springen",
  home: "FRAMEHALL Startseite",
  menu: "Menü",
  nav: [
    ["#bildschirme", "Bildschirme"],
    ["#funktionen", "Funktionen"],
    ["#installieren", "Selbst hosten"],
    ["doc:", "Doku"],
    ["api:", "API"],
    ["repo:", "GitHub"],
  ],
  langSwitch: { label: "English", short: "EN", title: "This page in English" },
  hero: {
    title: "Dein persönliches Kino.",
    lead: "FRAMEHALL ist eine freie Medienplattform für deinen eigenen Server. Deine Filme und Serien, sauber sortiert, mit Profilen für die ganze Familie: im Browser und auf iPhone, iPad und Apple TV.",
    primary: ["#installieren", "Selbst hosten"],
    secondary: ["repo:", "Quellcode auf GitHub"],
    facts: ["Open Source (AGPL-3.0)", "Nicht-kommerzielles Projekt", "Deutsch und Englisch"],
    image: "Ein dunkler Gang aus Sichtbeton. Am Ende steht eine Tür offen, aus der violettes Licht fällt.",
  },
  statement: {
    title: "Kein Konto bei uns. Kein Abo. Keine Werbung.",
    body: [
      "FRAMEHALL läuft auf Hardware, die dir gehört: einem Mini-PC im Regal, einem NAS mit Debian oder einem gemieteten Server. Bibliothek, Konten und Wiedergabestand bleiben dort.",
      "Nach außen spricht dein Server nur, wenn du es willst: für Titel und Bilder bei TMDB und TVmaze (abschaltbar) und für Quellen, die du selbst einschaltest. Es gibt keine Telemetrie.",
    ],
  },
  screens: {
    id: "bildschirme",
    title: "Auf jedem Bildschirm zu Hause.",
    lead: "Native Apps für iPhone, iPad und Apple TV, dazu FRAMEHALL Studio im Browser. Alle sprechen mit deinem Server über dieselbe offene API.",
    apps: {
      title: "iPhone, iPad und Apple TV",
      text: "Startseite mit Meine Liste, Weiterschauen und Nächste Folge, Suche nach Titeln, Personen und Jahrzehnten, Downloads für unterwegs und Top Shelf auf dem Apple TV.",
    },
    shots: {
      tv: ["apple-tv-home-de.webp", "Apple TV: Startseite mit Meine Liste"],
      tablet: ["ipad-title-de.webp", "iPad: Titelseite mit Besetzung, Tonspuren und Untertiteln"],
      phones: [
        ["iphone-home-de.webp", "iPhone: Start"],
        ["iphone-profiles-de.webp", "iPhone: Wer schaut gerade?"],
        ["iphone-settings-de.webp", "iPhone: Einstellungen"],
      ],
      studio: [
        ["studio-hall-de.webp", "Studio: Profilwahl in der Halle"],
        ["studio-users-de.webp", "Studio: Benutzer verwalten"],
      ],
    },
    studio: {
      title: "FRAMEHALL Studio im Browser",
      text: "Einrichtung, Anmeldung, Profile mit PIN, Benutzer, angemeldete Geräte, Servereinstellungen, Bibliotheken und Quellen. Der Web-Player folgt.",
    },
    fineprint:
      "Bildschirmfotos mit Beispieldaten. Filmtitel und Personen darin sind frei erfunden. Die Apps sind noch nicht im App Store.",
  },
  features: {
    id: "funktionen",
    title: "Was drin ist.",
    lead: "Alles hier ist gebaut und getestet. Was noch fehlt, steht weiter unten unter „Stand heute“.",
    groups: [
      {
        title: "Bibliothek",
        items: [
          ["Ordner werden Bibliotheken.", " Du wählst sie in Studio, FRAMEHALL liest Filme und Serien daraus und analysiert jede Datei."],
          ["Titel, Bilder, Besetzung.", " Von TMDB (mit deinem eigenen Schlüssel) und TVmaze, IMDb-Bewertungen auf Wunsch."],
          ["Suche,", " die Titel, Personen, Jahre, Jahrzehnte und Genres kennt."],
          ["Startseite", " mit Weiterschauen, Nächste Folge, Neu hinzugefügt und Meine Liste."],
        ],
      },
      {
        title: "Wiedergabe",
        items: [
          ["Der Server entscheidet pro Gerät:", " Direct Play, Remux, Direct Stream oder Umwandlung nach HLS."],
          ["Die Stelle bleibt gemerkt,", " pro Profil und auf jedem Gerät."],
          ["Untertitel und Tonspuren,", " dazu erkannte Marken für Intro, Rückblick und Abspann."],
          ["Downloads für unterwegs:", " der Server erstellt eine passende MP4-Kopie für iPhone und iPad."],
        ],
      },
      {
        title: "Familie und Konten",
        items: [
          ["Profile mit Bild und 4-stelliger PIN,", " jedes mit eigener Liste und eigenem Fortschritt."],
          ["Kinderprofile", " sehen nur Titel innerhalb ihrer Altersgrenze."],
          ["Rollen und Rechte:", " Eigentümer, Administrator, Mitglied, Kinderkonto."],
          ["Angemeldete Geräte", " sehen und abmelden, sensible Schritte nur nach erneuter Passworteingabe."],
        ],
      },
      {
        title: "Selbst hosten",
        items: [
          ["Installer für Debian", " mit Systemprüfung, Vorschau und unbeaufsichtigtem Modus."],
          ["HTTPS von Anfang an:", " mit eigener Zertifizierungsstelle im Heimnetz oder Let’s Encrypt für deine Domain."],
          ["Sicherung und Wiederherstellung,", " Update mit automatischem Rollback, Reparatur und Diagnose."],
          ["Deinstallieren", " lässt deine Medien unangetastet."],
        ],
      },
      {
        title: "Quellen",
        items: [
          ["MediathekView", " für ARD, ZDF, ARTE und 3sat: private Kopien erst, wenn die Administration das bestätigt. Standardmäßig aus."],
          ["Direkte Links und lokale Ordner", " als Quelle, dazu Abos, die neue Folgen holen."],
          ["YouTube", " ist standardmäßig aus und lädt nur mit nachgewiesenem Recht."],
          ["Keine Umgehung", " von Geosperren oder Kopierschutz, nie."],
        ],
      },
      {
        title: "Sicherheit",
        items: [
          ["Jeder Dienst ohne root,", " mit schreibgeschütztem Dateisystem und ohne Zusatzrechte."],
          ["Dein Medienordner", " ist nur lesend eingebunden."],
          ["Nur der Download-Dienst", " darf ins Internet, und nur über einen prüfenden Proxy."],
          ["Öffentliches Bedrohungsmodell", " und ein geregelter Weg, Lücken vertraulich zu melden."],
        ],
      },
    ],
  },
  install: {
    id: "installieren",
    title: "Ein Server. Ein Installer.",
    text: "Der Installer prüft dein System, installiert Docker, wenn es fehlt, richtet HTTPS ein und startet FRAMEHALL. Bis zum ersten Release baust du das Image aus dem Quellcode, das dauert ein paar Minuten.",
    reqs: [
      ["System", "Debian 12 oder 13, amd64 oder arm64"],
      ["Docker", "Engine 28 oder neuer"],
      ["Speicher", "2 GB RAM empfohlen, 1 GB mindestens"],
      ["Platz", "20 GB frei empfohlen, plus deine Medien"],
    ],
    terminalTitle: "Auf deinem Server",
    commands: [
      "# Quellcode holen",
      "git clone https://github.com/Luca-Partikel/FRAMEHALL.git",
      "cd FRAMEHALL",
      "",
      "# Image bauen",
      "docker build --tag framehall-core:local --file core/Dockerfile .",
      "",
      "# Installer starten",
      "cd installer",
      "uv sync",
      "sudo .venv/bin/framehall-installer",
    ],
    caption: "Ohne Docker startest du zuerst den Installer: er richtet Docker ein, danach baust du das Image und machst weiter.",
    guide: ["doc:install/", "Vollständige Anleitung"],
    after: [
      ["Einrichtungscode", "Der Installer zeigt einen Code. Damit legst du in Studio den ersten Administrator an."],
      ["Apps verbinden", "Adresse eingeben, Fingerabdruck des Zertifikats vergleichen, anmelden."],
      ["Aktuell bleiben", "Neue Versionen mit einem Befehl, inklusive Sicherung und Rollback."],
    ],
  },
  status: {
    id: "stand",
    title: "Stand heute.",
    lead: "FRAMEHALL ist jung. Ehrlich aufgeschrieben, was läuft, woran gearbeitet wird und was geplant ist.",
    columns: [
      {
        kind: "done",
        title: "Läuft",
        items: [
          "Server mit Bibliotheken, Metadaten, Suche und Streaming",
          "Profile, Konten, Rechte und Geräte",
          "Apps für iPhone, iPad und Apple TV (aus dem Quellcode)",
          "Studio: Einrichtung, Verwaltung, Bibliotheken und Quellen",
          "Installer mit Sicherung, Update und Reparatur",
        ],
      },
      {
        kind: "doing",
        title: "In Arbeit",
        items: [
          "Web-Player in Studio",
          "Automatische Regeln für Downloads",
        ],
      },
      {
        kind: "later",
        title: "Geplant",
        items: [
          "Fertige Releases mit signiertem Installer",
          "Apps im App Store",
          "Grafikkarten-Beschleunigung beim Umwandeln",
          "Sammlungen und Duplikat-Erkennung",
          "Plugins mit Rechtemodell",
        ],
      },
    ],
    callout: [
      "Frühe Version.",
      " Installiere FRAMEHALL auf einem Rechner, den du notfalls neu aufsetzen kannst, und behalte eine Kopie deiner Medien.",
    ],
  },
  dev: {
    id: "entwickler",
    title: "Für Entwickler.",
    text: "Alles, was Studio und die Apps können, läuft über eine dokumentierte API: OpenAPI 3.1, Fehler als Problem Details nach RFC 9457, Live-Ereignisse über WebSocket. Baue dein eigenes Werkzeug, deine eigene App oder hilf beim Kern mit.",
    links: [
      ["api:", "API-Referenz", "api.framehall.de"],
      ["doc:", "Dokumentation", "doc.framehall.de"],
      ["doc:contributing/", "Mitmachen", "Entwicklungsumgebung und Regeln"],
    ],
    sampleTitle: "Server erkennen, ohne Anmeldung",
  },
  open: {
    id: "open-source",
    title: "Offen. Und nicht zu verkaufen.",
    text: [
      "FRAMEHALL ist freie Software unter der GNU Affero General Public License v3. Du darfst es nutzen, untersuchen, verändern und weitergeben. Wer eine veränderte Version für andere im Netz betreibt, gibt ihnen auch den Quellcode.",
      "Es ist ein nicht-kommerzielles Projekt: keine Firma dahinter, keine Bezahlversion, keine Werbung. Name und Logo gehören nicht zur Softwarelizenz.",
    ],
    image: "Eine Reihe Filmdosen in einer beleuchteten Nische einer Betonwand.",
    primary: ["repo:", "Zum Quellcode"],
    secondary: ["doc:security/", "Sicherheitslücke melden"],
  },
  footer: {
    tagline: "Dein persönliches Kino.",
    columns: [
      ["Produkt", [["#funktionen", "Funktionen"], ["#bildschirme", "Bildschirme"], ["#installieren", "Selbst hosten"], ["#stand", "Stand heute"]]],
      ["Dokumentation", [["doc:install/", "Installation"], ["doc:", "Alle Anleitungen"], ["api:", "API-Referenz"], ["doc:changelog/", "Änderungen"]]],
      ["Projekt", [["repo:", "GitHub"], ["repo:LICENSE", "Lizenz (AGPL-3.0)"], ["doc:security/", "Sicherheit"], ["doc:contributing/", "Mitmachen"]]],
      ["Rechtliches", [["www:impressum/", "Impressum"], ["www:datenschutz/", "Datenschutz"]]],
    ],
    small: ["Open Source (AGPL-3.0) · Nicht-kommerzielles Projekt", "Filmtitel in den Bildschirmfotos sind frei erfunden."],
  },
};

export const en = {
  lang: "en",
  path: "en/",
  title: "FRAMEHALL – Your Personal Cinema",
  description:
    "FRAMEHALL is a free media platform for your own server: films and series, profiles for the whole family, in the browser and on iPhone, iPad and Apple TV. Open source, with no account, subscription or ads.",
  skip: "Skip to content",
  home: "FRAMEHALL home",
  menu: "Menu",
  nav: [
    ["#screens", "Screens"],
    ["#features", "Features"],
    ["#install", "Self-hosting"],
    ["doc:", "Docs"],
    ["api:", "API"],
    ["repo:", "GitHub"],
  ],
  langSwitch: { label: "Deutsch", short: "DE", title: "Diese Seite auf Deutsch" },
  hero: {
    title: "Your personal cinema.",
    lead: "FRAMEHALL is a free media platform for your own server. Your films and series, neatly organised, with profiles for the whole family: in the browser and on iPhone, iPad and Apple TV.",
    primary: ["#install", "Host it yourself"],
    secondary: ["repo:", "Source on GitHub"],
    facts: ["Open source (AGPL-3.0)", "Non-commercial project", "English and German"],
    image: "A dark corridor of board-formed concrete. At its end a door stands open and violet light falls out.",
  },
  statement: {
    title: "No account with us. No subscription. No ads.",
    body: [
      "FRAMEHALL runs on hardware you own: a mini PC on a shelf, a NAS with Debian or a rented server. Your library, accounts and watch progress stay there.",
      "Your server only talks to the outside when you want it to: for titles and artwork from TMDB and TVmaze (you can turn that off) and for sources you switch on yourself. There is no telemetry.",
    ],
  },
  screens: {
    id: "screens",
    title: "At home on every screen.",
    lead: "Native apps for iPhone, iPad and Apple TV, and FRAMEHALL Studio in the browser. All of them talk to your server through the same open API.",
    apps: {
      title: "iPhone, iPad and Apple TV",
      text: "A home screen with My List, Continue watching and Next up, search by title, people and decade, downloads for the road and Top Shelf on Apple TV.",
    },
    shots: {
      tv: ["apple-tv-home-de.webp", "Apple TV: home with My List (German interface)"],
      tablet: ["ipad-title-de.webp", "iPad: title page with cast, audio tracks and subtitles"],
      phones: [
        ["iphone-home-de.webp", "iPhone: home"],
        ["iphone-profiles-de.webp", "iPhone: who’s watching?"],
        ["iphone-settings-de.webp", "iPhone: settings"],
      ],
      studio: [
        ["studio-hall-en.webp", "Studio: choosing a profile in the hall"],
        ["studio-users-en.webp", "Studio: managing users"],
      ],
    },
    studio: {
      title: "FRAMEHALL Studio in the browser",
      text: "Setup, sign-in, profiles with PINs, users, signed-in devices, server settings, libraries and sources. The web player comes next.",
    },
    fineprint:
      "Screenshots with sample data. Film titles and people in them are made up. The apps are not in the App Store yet.",
  },
  features: {
    id: "features",
    title: "What’s inside.",
    lead: "Everything here is built and tested. What is still missing is listed further down under “Where it stands”.",
    groups: [
      {
        title: "Library",
        items: [
          ["Folders become libraries.", " You pick them in Studio; FRAMEHALL reads the films and series in them and analyses every file."],
          ["Titles, artwork, cast.", " From TMDB (with your own key) and TVmaze, IMDb ratings if you want them."],
          ["Search", " that knows titles, people, years, decades and genres."],
          ["A home screen", " with Continue watching, Next up, Recently added and My List."],
        ],
      },
      {
        title: "Playback",
        items: [
          ["The server decides per device:", " Direct Play, remux, Direct Stream or transcoding to HLS."],
          ["Your place is kept,", " per profile and on every device."],
          ["Subtitles and audio tracks,", " plus detected markers for intros, recaps and credits."],
          ["Downloads for the road:", " the server makes a fitting MP4 copy for iPhone and iPad."],
        ],
      },
      {
        title: "Family and accounts",
        items: [
          ["Profiles with a picture and a 4-digit PIN,", " each with its own list and progress."],
          ["Child profiles", " only see titles within their age limit."],
          ["Roles and permissions:", " owner, administrator, member, child account."],
          ["Signed-in devices", " you can see and sign out; sensitive steps ask for the password again."],
        ],
      },
      {
        title: "Self-hosting",
        items: [
          ["An installer for Debian", " with a system check, a preview and an unattended mode."],
          ["HTTPS from the start:", " with its own certificate authority at home or Let’s Encrypt for your domain."],
          ["Backup and restore,", " updates with automatic rollback, repair and diagnostics."],
          ["Uninstalling", " leaves your media untouched."],
        ],
      },
      {
        title: "Sources",
        items: [
          ["MediathekView", " for ARD, ZDF, ARTE and 3sat: private copies only after the administrator confirms. Off by default."],
          ["Direct links and local folders", " as sources, with subscriptions that fetch new episodes."],
          ["YouTube", " is off by default and only downloads with a recorded right to do so."],
          ["No circumvention", " of geo-blocking or copy protection, ever."],
        ],
      },
      {
        title: "Security",
        items: [
          ["Every service runs without root,", " on a read-only file system and without extra capabilities."],
          ["Your media folder", " is mounted read-only."],
          ["Only the download service", " may reach the internet, and only through a checking proxy."],
          ["A public threat model", " and a private way to report vulnerabilities."],
        ],
      },
    ],
  },
  install: {
    id: "install",
    title: "One server. One installer.",
    text: "The installer checks your system, installs Docker if it is missing, sets up HTTPS and starts FRAMEHALL. Until the first release you build the image from source, which takes a few minutes.",
    reqs: [
      ["System", "Debian 12 or 13, amd64 or arm64"],
      ["Docker", "Engine 28 or newer"],
      ["Memory", "2 GB RAM recommended, 1 GB minimum"],
      ["Disk", "20 GB free recommended, plus your media"],
    ],
    terminalTitle: "On your server",
    commands: [
      "# Get the source",
      "git clone https://github.com/Luca-Partikel/FRAMEHALL.git",
      "cd FRAMEHALL",
      "",
      "# Build the image",
      "docker build --tag framehall-core:local --file core/Dockerfile .",
      "",
      "# Start the installer",
      "cd installer",
      "uv sync",
      "sudo .venv/bin/framehall-installer",
    ],
    caption: "Without Docker, start the installer first: it sets Docker up, then you build the image and continue.",
    guide: ["doc:install/", "Full installation guide"],
    after: [
      ["Setup code", "The installer shows a code. With it you create the first administrator in Studio."],
      ["Connect the apps", "Enter the address, compare the certificate’s fingerprint, sign in."],
      ["Stay current", "New versions with one command, including a backup and rollback."],
    ],
  },
  status: {
    id: "status",
    title: "Where it stands.",
    lead: "FRAMEHALL is young. Here is, honestly, what runs, what is being built and what is planned.",
    columns: [
      {
        kind: "done",
        title: "Runs today",
        items: [
          "Server with libraries, metadata, search and streaming",
          "Profiles, accounts, permissions and devices",
          "Apps for iPhone, iPad and Apple TV (built from source)",
          "Studio: setup, administration, libraries and sources",
          "Installer with backup, update and repair",
        ],
      },
      {
        kind: "doing",
        title: "In progress",
        items: ["Web player in Studio", "Automatic rules for downloads"],
      },
      {
        kind: "later",
        title: "Planned",
        items: [
          "Releases with a signed installer",
          "Apps in the App Store",
          "Graphics card acceleration for transcoding",
          "Collections and duplicate detection",
          "Plugins with a permission model",
        ],
      },
    ],
    callout: [
      "Early version.",
      " Install FRAMEHALL on a machine you can set up again if you have to, and keep a copy of your media.",
    ],
  },
  dev: {
    id: "developers",
    title: "For developers.",
    text: "Everything Studio and the apps do goes through a documented API: OpenAPI 3.1, errors as RFC 9457 problem details, live events over WebSocket. Build your own tool, your own app, or help with the core.",
    links: [
      ["api:", "API reference", "api.framehall.de"],
      ["doc:", "Documentation", "doc.framehall.de"],
      ["doc:contributing/", "Contributing", "Development setup and rules"],
    ],
    sampleTitle: "Recognise a server before signing in",
  },
  open: {
    id: "open-source",
    title: "Open. And not for sale.",
    text: [
      "FRAMEHALL is free software under the GNU Affero General Public License v3. You may use, study, change and share it. If you run a changed version for other people over a network, you offer them its source code too.",
      "It is a non-commercial project: no company behind it, no paid edition, no ads. The name and logo are not part of the software licence.",
    ],
    image: "A row of film canisters in a lit niche of a concrete wall.",
    primary: ["repo:", "Go to the source"],
    secondary: ["doc:security/", "Report a vulnerability"],
  },
  footer: {
    tagline: "Your personal cinema.",
    columns: [
      ["Product", [["#features", "Features"], ["#screens", "Screens"], ["#install", "Self-hosting"], ["#status", "Where it stands"]]],
      ["Documentation", [["doc:install/", "Installation"], ["doc:", "All guides"], ["api:", "API reference"], ["doc:changelog/", "Changelog"]]],
      ["Project", [["repo:", "GitHub"], ["repo:LICENSE", "Licence (AGPL-3.0)"], ["doc:security/", "Security"], ["doc:contributing/", "Contributing"]]],
      ["Legal", [["www:en/legal-notice/", "Legal notice"], ["www:en/privacy/", "Privacy"]]],
    ],
    small: ["Open source (AGPL-3.0) · Non-commercial project", "Film titles in the screenshots are made up."],
  },
};
