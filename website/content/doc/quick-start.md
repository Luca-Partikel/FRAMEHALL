# Quick start

From an empty server to FRAMEHALL with your first library. This page is the
short path; the [installation guide](/docs/INSTALLATION.md) has every option
and detail.

> **Early version.** FRAMEHALL has no release yet: you build its image from
> the source. Use a machine you can set up again, and keep a copy of your
> media.

## What you need

- A computer with **Debian 12 or 13** (amd64 or arm64): a mini PC, a NAS that
  runs Debian or a rented server. Ubuntu 22.04 or newer is expected to work
  but is not tested.
- **2 GB of memory** (1 GB at least) and **20 GB of free disk space**, plus
  room for your media.
- Root access, for example over SSH.
- Optional: a **domain name** pointing at the server, if FRAMEHALL should get
  a public Let's Encrypt certificate. Without one, FRAMEHALL uses its own
  certificate authority, and every device confirms its fingerprint once
  ([why](/docs/adr/0015-https-by-default.md)).
- Optional: a free **TMDB** account for film details. Series work without a
  key, through TVmaze.

## 1. Get the source

```sh
sudo apt update
sudo apt install -y git curl
curl -LsSf https://astral.sh/uv/install.sh | sh     # uv runs the installer's screens
git clone https://github.com/Luca-Partikel/FRAMEHALL.git
cd FRAMEHALL/installer
uv sync
```

## 2. Docker

FRAMEHALL needs **Docker Engine 28 or newer**. Debian's own `docker.io`
package is older: if it is installed, remove it first
(`sudo apt remove docker.io`).

Without Docker, start the installer now. It installs Docker Engine and the
Compose plugin from Docker's own repository:

```sh
sudo .venv/bin/framehall-installer
```

## 3. Build the image

From the top folder of the checkout (this takes a few minutes):

```sh
cd ~/FRAMEHALL
sudo docker build --tag framehall-core:local --file core/Dockerfile .
```

## 4. Install

```sh
cd installer
sudo .venv/bin/framehall-installer
```

- **Install FRAMEHALL** uses the recommended settings: data in
  `/srv/framehall`, HTTPS with FRAMEHALL's own certificate authority, the
  server's host name and its addresses on your network.
- **Custom installation** lets you choose a separate media folder (a NAS
  share, for example) and a public certificate for your domain.
- If you started the installer for Docker in step 2, choose
  **Continue the installation**.

The installer shows the plan before it changes anything. It asks for the
optional TMDB key (paste the **API read access token**, the long one that
starts with `eyJ`) and the language and country for titles and age ratings.

At the end it prints:

- the **addresses** of your server,
- the **fingerprint** of FRAMEHALL's root certificate (with its own
  certificate authority), which your devices show when they connect: accept
  it only if it matches,
- a one-time **setup code** for the first administrator.

## 5. Create the administrator

Open the address in a browser. Studio asks for the setup code, then for the
administrator's user name and password (at least 15 characters), then for a
name for your server. You are signed in afterwards.

Add a TMDB key later, or replace it, with:

```sh
sudo .venv/bin/framehall-installer tmdb-key --yes
```

## 6. Add your media

Put your films and series into the media folder, by default
`/srv/framehall/media` on the server, in folders such as `Films` and
`Series`. The layouts FRAMEHALL recognises are in
[Naming your files](/docs/metadata/NAMING.md). FRAMEHALL never writes to
these folders.

Then, in Studio, open **Libraries** and choose **Add library**. Give it a
name, say what's in it (Films, Series, Music or Videos) and choose its folder
with **Add folder**: Studio lists the server's media folders, so open the media
folder and choose `Films`. FRAMEHALL starts scanning right away and later finds
new files on its own; after copying files in, **Scan for new files** picks them
up at once. Add one library for each kind, for example `Films` and `Series`.

Scripts can do the same through the API: see
[Libraries](api:reference/libraries/) in the API reference.

## 7. Connect the apps

The apps for iPhone, iPad and Apple TV are not in the App Store yet; they
build from the source with Xcode ([apps](/apple/README.md)). In the app,
enter the server's address, compare the certificate fingerprint if the app
shows one, and sign in.

## Keep it current

Build every new version under its own tag and let the installer switch to
it. It backs up first and rolls back by itself if the new version does not
start:

```sh
cd ~/FRAMEHALL
git pull
tag="framehall-core:$(git rev-parse --short=12 HEAD)"
sudo docker build --tag "$tag" --file core/Dockerfile .
cd installer
uv sync
sudo .venv/bin/framehall-installer update --image "$tag"
```

`backup`, `restore`, `rollback`, `repair` and `diagnose` are described in
[Maintaining an installation](/docs/INSTALLATION.md#maintaining-an-installation).
