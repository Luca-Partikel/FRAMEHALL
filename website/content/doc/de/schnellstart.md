# Schnellstart

Von einem leeren Server zu FRAMEHALL mit deiner ersten Bibliothek. Diese
Seite ist der kurze Weg; alle Optionen und Details stehen in der
[Installationsanleitung](/docs/INSTALLATION.md) (Englisch).

> **Frühe Version.** FRAMEHALL hat noch kein Release: Du baust das Image aus
> dem Quellcode. Nimm einen Rechner, den du notfalls neu aufsetzen kannst,
> und behalte eine Kopie deiner Medien.

## Was du brauchst

- Einen Rechner mit **Debian 12 oder 13** (amd64 oder arm64): einen Mini-PC,
  ein NAS mit Debian oder einen gemieteten Server. Ubuntu ab 22.04 sollte
  funktionieren, ist aber nicht getestet.
- **2 GB Arbeitsspeicher** (mindestens 1 GB) und **20 GB freien Platz**,
  dazu Platz für deine Medien.
- Root-Zugang, zum Beispiel per SSH.
- Optional: eine **Domain**, die auf den Server zeigt, wenn FRAMEHALL ein
  öffentliches Zertifikat von Let's Encrypt bekommen soll. Ohne Domain nutzt
  FRAMEHALL eine eigene Zertifizierungsstelle, und jedes Gerät bestätigt
  einmal ihren Fingerabdruck ([warum](/docs/adr/0015-https-by-default.md)).
- Optional: ein kostenloses **TMDB**-Konto für Filmdetails. Serien gehen auch
  ohne Schlüssel, über TVmaze.

## 1. Quellcode holen

```sh
sudo apt update
sudo apt install -y git curl
curl -LsSf https://astral.sh/uv/install.sh | sh     # uv startet die Installer-Oberfläche
git clone https://github.com/Luca-Partikel/FRAMEHALL.git
cd FRAMEHALL/installer
uv sync
```

## 2. Docker

FRAMEHALL braucht **Docker Engine 28 oder neuer**. Das Debian-Paket
`docker.io` ist älter: Ist es installiert, entferne es zuerst
(`sudo apt remove docker.io`).

Ohne Docker startest du jetzt den Installer. Er installiert Docker Engine
und das Compose-Plugin aus Dockers eigener Paketquelle:

```sh
sudo .venv/bin/framehall-installer
```

## 3. Image bauen

Im obersten Ordner des Quellcodes (das dauert ein paar Minuten):

```sh
cd ~/FRAMEHALL
sudo docker build --tag framehall-core:local --file core/Dockerfile .
```

## 4. Installieren

```sh
cd installer
sudo .venv/bin/framehall-installer
```

- **Install FRAMEHALL** nimmt die empfohlenen Einstellungen: Daten in
  `/srv/framehall`, HTTPS mit FRAMEHALLs eigener Zertifizierungsstelle, den
  Namen des Servers und seine Adressen in deinem Netz.
- **Custom installation** lässt dich einen eigenen Medienordner wählen (zum
  Beispiel eine NAS-Freigabe) und ein öffentliches Zertifikat für deine
  Domain.
- Hast du den Installer in Schritt 2 schon für Docker gestartet, wähle
  **Continue the installation**.

Der Installer zeigt den Plan, bevor er etwas ändert. Er fragt nach dem
optionalen TMDB-Schlüssel (nimm das **API Read Access Token**, das lange,
das mit `eyJ` beginnt) sowie nach Sprache und Land für Titel und
Altersfreigaben.

Am Ende zeigt er:

- die **Adressen** deines Servers,
- den **Fingerabdruck** von FRAMEHALLs Stammzertifikat (bei eigener
  Zertifizierungsstelle). Deine Geräte zeigen ihn beim Verbinden: Bestätige
  ihn nur, wenn er übereinstimmt,
- einen einmaligen **Einrichtungscode** für den ersten Administrator.

## 5. Administrator anlegen

Öffne die Adresse im Browser. Studio fragt nach dem Einrichtungscode, dann
nach Benutzername und Passwort des Administrators (mindestens 15 Zeichen)
und nach einem Namen für deinen Server. Danach bist du angemeldet.

Einen TMDB-Schlüssel fügst du später so hinzu oder ersetzt ihn:

```sh
sudo .venv/bin/framehall-installer tmdb-key --yes
```

## 6. Medien hinzufügen

Leg deine Filme und Serien in den Medienordner, standardmäßig
`/srv/framehall/media` auf dem Server, in Ordner wie `Filme` und `Serien`.
Welche Ordner- und Dateinamen FRAMEHALL erkennt, steht unter
[Naming your files](/docs/metadata/NAMING.md). FRAMEHALL schreibt nie in
diese Ordner.

Öffne dann in Studio **Bibliotheken** und wähle **Bibliothek hinzufügen**.
Gib ihr einen Namen, sag, was drin ist (Filme, Serien, Musik oder Videos), und
wähle ihren Ordner mit **Ordner hinzufügen**: Studio zeigt die Medienordner des
Servers, also öffne den Medienordner und wähle `Filme`. FRAMEHALL beginnt sofort
mit dem Durchsuchen und findet neue Dateien später selbst; nachdem du Dateien
hineinkopiert hast, holt **Nach neuen Dateien suchen** sie sofort. Leg für jede
Art eine eigene Bibliothek an, zum Beispiel `Filme` und `Serien`.

Skripte können das auch über die API: siehe
[Libraries](api:reference/libraries/) in der API-Referenz.

## 7. Apps verbinden

Die Apps für iPhone, iPad und Apple TV sind noch nicht im App Store; du baust
sie mit Xcode aus dem Quellcode ([Apps](/apple/README.md)). Gib in der App
die Adresse deines Servers ein, vergleiche den Fingerabdruck, falls die App
einen zeigt, und melde dich an.

## Aktuell bleiben

Bau jede neue Version unter einem eigenen Namen und lass den Installer
wechseln. Er sichert vorher und geht von selbst zurück, wenn die neue
Version nicht startet:

```sh
cd ~/FRAMEHALL
git pull
tag="framehall-core:$(git rev-parse --short=12 HEAD)"
sudo docker build --tag "$tag" --file core/Dockerfile .
cd installer
uv sync
sudo .venv/bin/framehall-installer update --image "$tag"
```

`backup`, `restore`, `rollback`, `repair` und `diagnose` beschreibt
[Maintaining an installation](/docs/INSTALLATION.md#maintaining-an-installation).
