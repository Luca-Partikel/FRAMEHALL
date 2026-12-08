# Source providers: research and download permissions

Status: **research (WP-S1), 2026-12-08; owner decision on Q3 added the
same day; YouTube provider implemented (WP-S3, [YOUTUBE.md](YOUTUBE.md)).**
This document records what each
planned Source Manager provider can do, what its operator's terms say about
downloading, and what FRAMEHALL will and will not offer. It is technical
research, not legal advice. Every open legal question in section 10 needs
the owner's decision, ideally after a legal review, before the matching
download feature is enabled by default.

Related: [ADR-0010](../adr/0010-source-manager.md) (provider model),
[ARCHITECTURE.md](../ARCHITECTURE.md) section 6 (source download flow),
[TASKS.md](../TASKS.md) section 4.3 (work packages S1 to S9).

## 1. How to read this document

- **Access** is how FRAMEHALL would obtain metadata and media.
- **Download permitted?** answers, per provider and content type, whether
  the operator's terms or the content's licence allow a third-party tool to
  store a copy. The answers are:
  - **Yes**: a licence or the operator explicitly allows it.
  - **No**: the operator's terms forbid it, or require prior written
    permission that FRAMEHALL does not have.
  - **Rights holder only**: allowed only when the FRAMEHALL administrator
    holds the rights or a licence (own uploads, explicit permission).
  - **Unclear**: no explicit permission found and the legal situation is
    open; FRAMEHALL treats it as **No** until the owner decides otherwise.
- **FRAMEHALL behaviour** is what the provider implementation does. Where a
  download is not permitted, FRAMEHALL offers metadata and an external
  playback link to the operator's own player, never a copy.

Rules that apply to every provider (ADR-0010):

1. Never bypass DRM, encryption, paywalls, logins, age verification or
   geo-blocking. Content that is DRM-protected or not available from the
   server's own location is reported as unavailable.
2. Downloads run only as persistent server-side jobs, never in the browser.
3. Every outgoing request goes through the URL safety checks of WP-S2
   (scheme allowlist, no private or internal addresses for remote providers).
4. The administrator sees, for every source, which rights basis FRAMEHALL
   relies on before a download starts.

## 2. Summary

| Provider | Content type | Access | Download permitted? | FRAMEHALL behaviour |
| --- | --- | --- | --- | --- |
| YouTube | Ordinary videos, playlists, channels | yt-dlp (web extraction); YouTube Data API v3 for metadata only | **No** (Terms of Service, section "Permissions and Restrictions") | Metadata, monitoring and external link. Download only with a recorded rights basis (next rows) |
| YouTube | Videos the administrator uploaded, or for which they hold written permission | yt-dlp | **Rights holder only** | Download after the administrator records the rights basis for the source |
| YouTube | Videos marked Creative Commons (CC BY) by the uploader | yt-dlp | **Unclear**: the licence allows reuse, the Terms still restrict the means of access | Treated as No until owner decision (Q1, Q2) |
| YouTube | Paid, rented, members-only, DRM-protected or age-gated content | none | **No** | Not supported; reported as unavailable |
| ARD Mediathek | Programmes, series, collections | yt-dlp extractors `ARDMediathek`, `ARDMediathekCollection`; no documented public API | **Unclear** (offline saving offered only inside the official apps; terms not yet reviewed) | Metadata, monitoring and external link; download disabled until Q3 is decided |
| ZDF Mediathek | Programmes, series, channels | yt-dlp extractors `zdf`, `zdf:channel`; no documented public API | **No**: copying or storing requires ZDF's prior written consent | Metadata, monitoring and external link |
| ZDF Mediathek | Clips published under CC BY 4.0 or CC BY-SA 4.0 (Terra X and other science clips) | yt-dlp `zdf`; ZDF offers a download button for them | **Yes** (licence) | Download offered, licence and attribution stored with the item |
| 3sat | Programmes | yt-dlp extractor `3sat` (built on the ZDF extractor) | **Unclear**; treated like ZDF (3sat is led by ZDF) | Metadata, monitoring and external link |
| ARTE | Programmes, playlists, categories | yt-dlp extractors `ArteTV`, `ArteTVPlaylist`, `ArteTVCategory` | **Unclear**; official app downloads exist only for rights-cleared programmes, with expiry | Metadata, monitoring and external link |
| ARD, ZDF, ARTE, 3sat via MediathekView | Programmes listed in the MediathekView film list | MediathekView film list or MediathekViewWeb API ([MEDIATHEKVIEW.md](MEDIATHEKVIEW.md)) | **Private copy after the administrator's confirmation** (owner decision on Q3, 2026-12-08) | Search, subscriptions and links; download only after the administrator confirmed private use; never past geo-blocking or DRM |
| Other channels of the film list (KiKA, PHOENIX, funk, DW, ORF, SRF, ...) | Programmes | As above | **Not decided** (Q6) | Search, subscriptions and links only |
| Direct URL | Single video or audio file over HTTP(S) | HTTP client (WP-S4) | **Rights holder only**: depends entirely on the file | Download after the administrator records the rights basis; strict SSRF checks |
| Local directory | Files already on the server or a mounted share | Filesystem, read-only (WP-S4) | **Yes** (the administrator's own storage) | Import; originals are never modified, moved or deleted |

## 3. YouTube

**Operator terms.** The YouTube Terms of Service (effective
15 December 2023, retrieved 2026-12-08) state under "Permissions and
Restrictions" that users may not "access, reproduce, download, distribute,
transmit, broadcast, display, sell, license, alter, modify" or otherwise use
any part of the Service or any Content, with two exceptions: (a) where the
Service expressly authorizes it, and (b) with YouTube's prior written
permission and, where applicable, the rights holders'. They also forbid accessing the
Service "using any automated means (such as robots, botnets or scrapers)"
except for public search engines, and forbid circumventing any part of the
Service. [S1]

**API terms.** The YouTube API Services Developer Policies forbid API clients
to "download, import, backup, cache, or store copies of YouTube audiovisual
content without YouTube's prior written approval" and to "make content
available for offline playback" (section III.E.1), and forbid scraping
YouTube applications (section III.E.6). The official Data API v3 therefore
cannot be used for downloads; it is only an option for metadata (titles,
descriptions, thumbnails, playlist and channel listings), needs an API key
per installation and is subject to a daily quota. [S2]

**Technical access.** yt-dlp (Unlicense, Python 3.11+, latest release
2026.12.6 published on PyPI on 2026-12-06) extracts YouTube videos,
playlists and channel tabs (extractors `youtube`, `youtube:playlist`,
`youtube:tab`). Full YouTube support needs the `yt-dlp-ejs` component and a
JavaScript runtime (deno by default); FFmpeg is needed to merge separate
video and audio streams. [S3] Extraction breaks whenever YouTube changes its
site, so the pinned version must be updated often (section 8).

**Metadata and quality.** yt-dlp returns title, description, uploader,
channel id, upload date, duration, thumbnails, chapters, licence field
(for example "Creative Commons Attribution license (reuse allowed)"),
available formats (resolutions up to the uploaded resolution, separate audio
and video streams), and subtitles (uploaded and automatic captions).
The fields FRAMEHALL maps and the test fixtures that pin them are described
in [YOUTUBE.md](YOUTUBE.md).

**Availability and geo restrictions.** Videos can be private, unlisted,
removed, age-restricted, members-only or blocked in some countries. FRAMEHALL
reports these states and never works around them (no cookies from a
browser, no proxies to change location, no age-gate bypass).

**Decision for FRAMEHALL.**

- The YouTube provider is **disabled by default**. Enabling it shows the
  administrator a summary of the Terms quoted above.
- Without a recorded rights basis, a YouTube source offers metadata,
  monitoring (new uploads appear in FRAMEHALL) and a link to watch on
  YouTube, but no download.
- A download is possible only when the administrator records a rights basis
  for the source: "I am the uploader" or "I have written permission from the
  rights holder". The basis and the time are stored with the source and
  shown in the download history.
- Whether a Creative Commons licence on a video is sufficient is open
  (Q1, Q2).
- Status: the provider and its download rules are implemented (WP-S3,
  [YOUTUBE.md](YOUTUBE.md)). The API records the rights basis per download
  and gives the Studio the terms URL and limitations ([API.md](API.md));
  per source with WP-S6.

## 4. ARD Mediathek

**Operator and access.** The ARD Mediathek is run by the ARD broadcasters.
No documented public developer API was found; community tools use the
JSON endpoints that the Mediathek's own apps use. yt-dlp ships the
`ARDMediathek` and `ARDMediathekCollection` extractors (and `ARDAudiothek`
for audio). [S3] Since October 2023, ARD and ZDF operate a shared streaming
network: each Mediathek also shows the other's programmes, and 3sat, ARTE,
funk, KiKA and phoenix appear in both. [S7] A FRAMEHALL item must therefore
keep the operator that actually serves the stream, not only the Mediathek
where it was found.

**Download permission.** The official ARD Mediathek apps offer "offline
verfügbar machen" for programmes; for computers, press articles point to the
third-party tool MediathekView. [S8] Netzwelt (March 2022) describes the
legality of third-party Mediathek downloaders as unclear and the official
app's offline function as the safe option. [S9] ARD's own terms of use were
not reviewed for this document (open item O1).

**Courts.** In January 2026 the Oberlandesgericht Köln (6 U 75/25) upheld an
injunction against a private streaming portal that had embedded the entire
ARD Mediathek, treating the Mediathek as a protected database and the
imitation of its appearance as unfair competition. [S10] FRAMEHALL is a
private, self-hosted tool, not a public portal, but the decision means
FRAMEHALL must not present broadcaster content as its own catalogue and must
not mirror Mediathek content for others.

**Availability and geo restrictions.** Programmes stay online for limited
periods ("Verweildauer") set in the broadcasters' telemedia concepts (the
2010 3sat concept, for example, assumed at most three months for most
programmes, longer for documentaries and education); licensing restrictions
can limit availability. [S13] Some items are available only "je nach
geografischer Verfügbarkeit", and public broadcasters are exempt from the EU
portability rules. [S11] FRAMEHALL stores
the availability end date when the source exposes it, removes the external
link after it, and reports geo-blocked items as unavailable.

**Quality and subtitles.** The Mediathek serves HLS and progressive MP4 in
several resolutions and, for many programmes, subtitles; exact formats are
recorded in the provider fixtures (WP-S8).

**Decision for FRAMEHALL.** Metadata, monitoring (new episodes of a
programme), availability tracking and external links. Owner decision on Q3
(2026-12-08): through the MediathekView provider, ARD programmes may be
downloaded as private copies once the installation's administrator has
confirmed private use; geo-blocking and DRM are never bypassed
([MEDIATHEKVIEW.md](MEDIATHEKVIEW.md)).

## 5. ZDF Mediathek

**Operator terms.** ZDF's terms of use (no version date given, retrieved
2026-12-08) allow use "ausschließlich zu privaten, nichtkommerziellen Zwecken
unter Einhaltung des Urheberrechts" and require "der vorherigen schriftlichen
Zustimmung des ZDF" for "die Vervielfältigung, Änderung, Verbreitung oder
Speicherung von Informationen oder Daten". Embedding ZDF videos by any method
other than ZDF's own player (for example framing) is "ausdrücklich
untersagt". [S4]

**Official download options.** ZDF's help pages say the ZDF app can store
almost all videos for offline viewing on the device, and that on the web
only videos carrying a Creative Commons licence can be downloaded ("Im Web
können nur Videos, die eine entsprechende CC-Lizenz (Creative-Commons-Lizenz)
tragen, heruntergeladen werden"). [S5] ZDF publishes Terra X and other
science clips under CC BY 4.0 and CC BY-SA 4.0 with a "Video herunterladen"
button in several qualities. [S6]

**Technical access.** yt-dlp extractors `zdf` and `zdf:channel`. [S3]

**Availability and geo restrictions.** As for ARD: limited availability
periods, some content limited to Germany; ZDF limits its 24/7 livestreams to
Germany "Aufgrund der Rechtelage". [S5]

**Decision for FRAMEHALL.**

- CC BY / CC BY-SA clips: download permitted. FRAMEHALL stores the licence,
  the author attribution and the source URL with the item and shows them in
  the item details (required by the licence).
- All other ZDF content: metadata, monitoring, availability tracking and an
  external link to zdf.de. The owner decided on Q3 (2026-12-08) that ZDF
  programmes may be downloaded through the MediathekView provider as private
  copies after the administrator's confirmation, like ARD, ARTE and 3sat,
  although ZDF's terms ask for prior written consent to storage (above).
  The confirmation is recorded with name and time in the provider settings.

## 6. 3sat

3sat is a joint offering of ZDF, ORF, SRG and ARD, with ZDF in the lead
for its online offering [S13]; the yt-dlp `3sat` extractor is built on the
ZDF extractor. [S3] 3sat's own terms of use were not reviewed for this
document (open item O2). FRAMEHALL treats 3sat like ZDF: metadata,
monitoring and external links; download for content that carries an
explicit open licence, and as a private copy through the MediathekView
provider after the administrator's confirmation (Q3).

## 7. ARTE

ARTE (ARTE G.E.I.E., Strasbourg) publishes programmes in several languages at
arte.tv. yt-dlp ships the `ArteTV`, `ArteTVPlaylist`, `ArteTVCategory` and
`ArteTVEmbed` extractors. [S3] ARTE's app offers offline downloads only on
programme pages where the rights allow it, and such downloads expired after
72 hours when the feature launched (2018 report; current limits unverified).
[S12] ARTE's general conditions of use were not reviewed for this document
(open item O3); availability differs by country and language version.

Decision for FRAMEHALL: metadata, monitoring and external links; private
copies through the MediathekView provider after the administrator's
confirmation (owner decision on Q3, 2026-12-08), for all ARTE language
editions in the film list.

## 8. Direct URLs and local directories

**Direct URLs (WP-S4).** A direct URL is a single media file served over
HTTP or HTTPS (for example a podcast enclosure or a file the administrator
published themselves). Whether a copy is permitted depends only on the file,
so FRAMEHALL asks the administrator to record the rights basis per source.
Security matters more than terms here: every URL and every redirect target is
validated (WP-S2), only `http` and `https` are accepted, URLs with embedded
credentials are rejected, and hosts that resolve to loopback, private,
link-local, carrier-grade NAT, multicast or reserved addresses are refused,
which also blocks cloud metadata endpoints. Response size and content type
are checked before data is written.

**Local directories (WP-S4).** Files already on the server or on a mounted
share. FRAMEHALL only reads them: originals are never modified, moved or
deleted. Every path is resolved (symlinks included) and must stay inside an
administrator-configured root; path traversal (`..`), absolute paths outside
the roots and special files (devices, sockets, FIFOs) are rejected.

## 9. Engineering consequences

- **Capability model (WP-S2).** Every provider declares its capabilities;
  "download" is a capability that the provider can have while a given item
  is still not permitted. The download decision is made per item from the
  provider's rules, the item's licence and DRM state, its availability and
  the source's recorded rights basis, and it carries a reason that the
  Studio shows to the user.
- **yt-dlp version policy (WP-S3).** yt-dlp is pinned in `core/uv.lock` and
  called through its Python API behind the provider interface. Because
  YouTube changes break extraction regularly, FRAMEHALL needs a documented
  update path for this one dependency (release notes and a CI job that runs
  the fixture tests against the new version). The YouTube provider's runner
  tests run real yt-dlp and fail when an update changes the internals that
  FRAMEHALL's safeguards rely on ([YOUTUBE.md](YOUTUBE.md) section 6).
- **No browser cookies, no impersonation, no proxies for location changes.**
  The provider configuration does not expose yt-dlp options that read browser
  cookies, impersonate other clients to evade blocks, or route through
  proxies to bypass geo restrictions.
- **Tests.** Provider tests use recorded, minimal fixtures; CI never contacts
  YouTube or the broadcasters.

## 10. Open questions

Legal questions for the owner (decide, ideally after legal review):

| ID | Question | Current default |
| --- | --- | --- |
| Q1 | May FRAMEHALL offer YouTube downloads at all, given that the Terms forbid downloads not "expressly authorized by the Service"? Is a recorded rights basis (own uploads, written permission) enough to ship the feature? | Download only with a recorded rights basis; provider disabled by default |
| Q2 | Does a Creative Commons licence on a YouTube video count as a rights basis, given that the Terms restrict the means of access independently of the licence? | Not counted |
| Q3 | May FRAMEHALL download ARD, ARTE and 3sat programmes for private use under § 53 UrhG (private copy of a lawfully published work, no technical protection circumvented), given that the operators offer offline saving only in their own apps and ZDF's terms require written consent for storage? | **Decided by the owner, 2026-12-08:** yes for ARD, ZDF, ARTE and 3sat through MediathekView, after the installation's administrator confirms private use; off until then; never past geo-blocking or DRM |
| Q4 | Which jurisdiction's rules are the reference for the default configuration? FRAMEHALL is international, the broadcasters are German, French and Austrian/Swiss partners. | German law for the broadcaster providers |
| Q5 | Should FRAMEHALL ask the broadcasters (ARD, ZDF, ARTE) for written permission or an official API for self-hosted private use? | Not contacted |
| Q6 | Should the private copy option also cover the other channels in the MediathekView film list: KiKA, PHOENIX and funk (run jointly by ARD and ZDF), DW, ORF and SRF? | Link only |

Research items still to complete (WP-S8 starts with these):

| ID | Item |
| --- | --- |
| O1 | Retrieve and quote ARD's terms of use for the ARD Mediathek |
| O2 | Retrieve and quote 3sat's terms of use |
| O3 | Retrieve and quote ARTE's general conditions of use and its current offline-download limits |
| O4 | Record the exact geo-restriction and availability fields each broadcaster's data exposes, from fixtures |
| O5 | Before a public release, tell the MediathekView team (info@mediathekview.de) that FRAMEHALL uses the film list and how it credits it (MEDIATHEKVIEW.md section 5) |

## 11. Sources

All retrieved on 2026-12-08 unless stated.

- [S1] YouTube Terms of Service, effective 15 December 2023: <https://www.youtube.com/terms>
- [S2] YouTube API Services Developer Policies: <https://developers.google.com/youtube/terms/developer-policies>; YouTube API Services Terms of Service: <https://developers.google.com/youtube/terms>
- [S3] yt-dlp on PyPI (version, licence, dependencies): <https://pypi.org/project/yt-dlp/>; extractor names verified by importing yt-dlp 2026.12.6 and listing its extractor classes
- [S4] ZDF Nutzungsbedingungen: <https://www.zdf.de/nutzungsbedingungen>
- [S5] ZDF Service und Hilfe, "Videos zum Download": <https://www.zdf.de/service-und-hilfe/videos-zum-download-100.html>
- [S6] ZDF press information on Creative Commons clips: <https://presseportal.zdf.de/fileadmin/zdf_upload/Wissenswertes/210114_creative-commons-clips.pdf>
- [S7] ifun.de, "ARD und ZDF: Gemeinsame Streaming-Plattform startet offiziell", 11 October 2023: <https://www.ifun.de/ard-und-zdf-gemeinsame-streaming-plattform-startet-offiziell-220247/>
- [S8] heise online, "ARD Mediathek: Inhalte downloaden", 9 March 2020: <https://www.heise.de/tipps-tricks/ARD-Mediathek-Inhalte-downloaden-4679194.html>
- [S9] netzwelt.de, Mediathek recording and legality, 6 March 2022: <https://www.netzwelt.de/news/198768-sendungen-mediathek-aufzeichnen-legal-inhalte-speichert.html>
- [S10] beck-aktuell, OLG Köln 6 U 75/25 (ARD Mediathek copied by a private streaming service), 27 February 2026: <https://www.beck-aktuell.de/heute-im-recht/rechtsprechung/olg-koeln-6u7525-unlauterer-wettbewerb-kopieren-ard-mediathek-privater-streaming-dienst-2026-02-27>
- [S11] netzpolitik.org, "Neues aus dem Fernsehrat (35): Login hilft gegen Altersbeschränkung, nicht gegen Geoblocking", February 2019: <https://netzpolitik.org/2019/neues-aus-dem-fernsehrat-35-login-hilft-gegen-altersbeschraenkung-nicht-gegen-geoblocking/>
- [S12] Macwelt, offline mode in the ARTE iOS app, 18 July 2018: <https://www.macwelt.de/article/975010/ios-offline-modus-in-arte-app-integriert.html>
- [S13] Telemedienkonzept 3sat, Mainz, 18 May 2010: <https://zdf.de/assets/telemedienkonzept-3sat-100~original>
- § 53 UrhG (private copies): <https://www.gesetze-im-internet.de/urhg/__53.html>
