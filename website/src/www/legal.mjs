// Legal notice (Impressum) and privacy policy of framehall.de, in German and English.
//
// The operator's name, address and e-mail are not in the repository. The build reads them
// from website/legal.json, or the file FRAMEHALL_SITE_LEGAL names (see legal.example.json).
// Without that file the pages say which details are missing, and the build warns.

import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { linkAssets, WEBSITE } from "../lib/common.mjs";
import { htmlDocument } from "../lib/layout.mjs";
import { esc } from "../lib/util.mjs";

const SITE = "www";

export function readLegal() {
  const file = process.env.FRAMEHALL_SITE_LEGAL ?? join(WEBSITE, "legal.json");
  if (!existsSync(file)) return null;
  const data = JSON.parse(readFileSync(file, "utf8"));
  for (const key of ["name", "street", "postalCode", "city", "country", "email"]) {
    if (typeof data[key] !== "string" || data[key].trim() === "") {
      throw new Error(`${file}: "${key}" is missing`);
    }
  }
  return data;
}

function address(legal, lang) {
  if (!legal) {
    return lang === "de"
      ? `<p class="missing">Name, Anschrift und E-Mail-Adresse des Anbieters fehlen noch. Der Build liest sie aus <code>website/legal.json</code>.</p>`
      : `<p class="missing">The operator’s name, address and e-mail address are still missing. The build takes them from <code>website/legal.json</code>.</p>`;
  }
  const country = lang === "de" ? legal.country : (legal.countryEn ?? legal.country);
  return `<address>${esc(legal.name)}<br>${esc(legal.street)}<br>${esc(legal.postalCode)} ${esc(legal.city)}<br>${esc(country)}</address>
<p>${lang === "de" ? "E-Mail" : "E-mail"}: <a href="mailto:${esc(legal.email)}">${esc(legal.email)}</a></p>`;
}

function logSentence(legal, lang) {
  const days = legal?.accessLogDays ?? 0;
  if (days === 0) {
    return lang === "de"
      ? "Der Webserver schreibt keine Zugriffsprotokolle. Die Daten werden nur für die Dauer der Verbindung verarbeitet."
      : "The web server keeps no access logs. The data is only processed for as long as the connection lasts.";
  }
  return lang === "de"
    ? `Der Webserver speichert diese Daten in Zugriffsprotokollen und löscht sie nach ${days} Tagen.`
    : `The web server stores this data in access logs and deletes it after ${days} days.`;
}

const HOSTER_DEFAULT = {
  de: "Hetzner Online GmbH, Industriestr. 25, 91710 Gunzenhausen, Deutschland",
  en: "Hetzner Online GmbH, Industriestr. 25, 91710 Gunzenhausen, Germany",
};

function impressum(legal, lang) {
  if (lang === "de") {
    return `<h1 class="display">Impressum</h1>
<h2>Anbieter</h2>
${address(legal, lang)}
<h2>Über dieses Projekt</h2>
<p>FRAMEHALL ist ein nicht-kommerzielles Open-Source-Projekt. Die Software ist kostenlos und frei nutzbar: Unter der <a href="https://github.com/Luca-Partikel/FRAMEHALL/blob/main/LICENSE">GNU Affero General Public License v3 (AGPL-3.0)</a> darf sie jeder nutzen, untersuchen, verändern und weitergeben.</p>
<p>Der Anbieter verdient mit FRAMEHALL und dieser Website kein Geld. Es gibt nichts zu kaufen, kein Abo, keine Werbung und kein Tracking. Diese Website stellt die Software nur vor und dokumentiert sie.</p>
<h2>Sicherheitslücken</h2>
<p>Bitte melde Sicherheitslücken vertraulich auf dem Weg, den die <a href="https://github.com/Luca-Partikel/FRAMEHALL/blob/main/SECURITY.md">Sicherheitsrichtlinie</a> beschreibt, nicht per E-Mail an die Adresse oben.</p>`;
  }
  return `<h1 class="display">Legal notice</h1>
<h2>Operator</h2>
${address(legal, lang)}
<h2>About this project</h2>
<p>FRAMEHALL is a non-commercial open-source project. The software is free of charge and free to use: under the <a href="https://github.com/Luca-Partikel/FRAMEHALL/blob/main/LICENSE">GNU Affero General Public License v3 (AGPL-3.0)</a>, anyone may use, study, change and share it.</p>
<p>The operator earns no money from FRAMEHALL or this website. There is nothing to buy, no subscription, no advertising and no tracking. This website only presents and documents the software.</p>
<h2>Vulnerabilities</h2>
<p>Please report vulnerabilities privately as the <a href="https://github.com/Luca-Partikel/FRAMEHALL/blob/main/SECURITY.md">security policy</a> describes, not by e-mail to the address above.</p>`;
}

function privacy(legal, lang, impressumHref) {
  const hoster = legal?.hoster?.[lang] ?? HOSTER_DEFAULT[lang];
  if (lang === "de") {
    return `<h1 class="display">Datenschutz</h1>
<p>Kurz gesagt: Diese Website setzt keine Cookies, zählt keine Besucher und lädt nichts von fremden Servern.</p>
<h2>Verantwortlich</h2>
<p>Verantwortlich ist der Anbieter aus dem <a href="${esc(impressumHref)}">Impressum</a>.</p>
<h2>Was beim Aufruf passiert</h2>
<p>Wenn du eine Seite aufrufst, schickt dein Browser technisch nötige Daten an den Server: deine IP-Adresse, Datum und Uhrzeit, die aufgerufene Adresse und die Kennung deines Browsers. Der Server braucht sie, um dir die Seite zu schicken und sich gegen Missbrauch zu schützen. Rechtsgrundlage ist unser berechtigtes Interesse an einer funktionierenden, sicheren Website (Art. 6 Abs. 1 lit. f DSGVO).</p>
<p>${esc(logSentence(legal, "de"))}</p>
<h2>Keine Cookies, kein Tracking, keine fremden Inhalte</h2>
<p>Die Website besteht aus festen Seiten, setzt keine Cookies und nutzt keine Analyse-, Werbe- oder Tracking-Dienste. Schriften, Bilder und Skripte kommen vom selben Server. Die Suche in der Dokumentation läuft in deinem Browser; deine Suchbegriffe verlassen ihn nicht.</p>
<h2>Hosting</h2>
<p>Der Server steht bei ${esc(hoster)}. Mit dem Anbieter besteht ein Vertrag zur Auftragsverarbeitung nach Art. 28 DSGVO.</p>
<h2>Links zu anderen Websites</h2>
<p>Links zu GitHub und anderen Seiten führen zu deren Anbietern. Dort gelten deren Datenschutzerklärungen.</p>
<h2>Deine Rechte</h2>
<p>Du hast das Recht auf Auskunft (Art. 15 DSGVO), Berichtigung (Art. 16), Löschung (Art. 17), Einschränkung der Verarbeitung (Art. 18) und Widerspruch (Art. 21). Schreib dafür an die E-Mail-Adresse im Impressum. Du kannst dich außerdem bei einer Datenschutz-Aufsichtsbehörde beschweren (Art. 77 DSGVO).</p>
<h2>FRAMEHALL auf deinem eigenen Server</h2>
<p>Diese Erklärung gilt für diese Website. Wenn du FRAMEHALL selbst betreibst, liegen die Daten auf deinem Server und du bist für sie verantwortlich. Die Software sendet keine Nutzungsdaten an das Projekt.</p>`;
  }
  return `<h1 class="display">Privacy</h1>
<p>In short: this website sets no cookies, counts no visitors and loads nothing from other servers.</p>
<h2>Who is responsible</h2>
<p>The operator named in the <a href="${esc(impressumHref)}">legal notice</a> is responsible.</p>
<h2>What happens when you open a page</h2>
<p>When you open a page, your browser sends data the connection needs to the server: your IP address, the date and time, the address you opened and your browser’s identification. The server needs it to send you the page and to protect itself against abuse. The legal basis is our legitimate interest in a working, secure website (Art. 6(1)(f) GDPR).</p>
<p>${esc(logSentence(legal, "en"))}</p>
<h2>No cookies, no tracking, no third-party content</h2>
<p>The website consists of fixed pages. It sets no cookies and uses no analytics, advertising or tracking services. Fonts, images and scripts come from the same server. The documentation search runs in your browser; your search terms never leave it.</p>
<h2>Hosting</h2>
<p>The server is hosted by ${esc(hoster)}, under a data processing agreement (Art. 28 GDPR).</p>
<h2>Links to other websites</h2>
<p>Links to GitHub and other sites lead to their operators, whose privacy policies apply there.</p>
<h2>Your rights</h2>
<p>You have the right of access (Art. 15 GDPR), rectification (Art. 16), erasure (Art. 17), restriction of processing (Art. 18) and to object (Art. 21). Write to the e-mail address in the legal notice. You can also lodge a complaint with a data protection supervisory authority (Art. 77 GDPR).</p>
<h2>FRAMEHALL on your own server</h2>
<p>This policy covers this website. When you run FRAMEHALL yourself, the data is on your server and you are responsible for it. The software sends no usage data to the project.</p>`;
}

export function legalPages(out, { assets, makeContext, header, footer, de, en }) {
  const legal = readLegal();
  if (!legal) {
    console.warn(
      "website: legal.json is missing. The legal notice and privacy pages say so; add the operator's details before publishing.",
    );
  }
  const pages = [
    { t: de, other: en, path: "impressum/", otherPath: "en/legal-notice/", title: "Impressum", kind: "impressum" },
    { t: de, other: en, path: "datenschutz/", otherPath: "en/privacy/", title: "Datenschutz", kind: "privacy" },
    { t: en, other: de, path: "en/legal-notice/", otherPath: "impressum/", title: "Legal notice", kind: "impressum" },
    { t: en, other: de, path: "en/privacy/", otherPath: "datenschutz/", title: "Privacy", kind: "privacy" },
  ];
  for (const page of pages) {
    const from = { site: SITE, path: page.path };
    const ctx = makeContext(out, from, assets);
    const lang = page.t.lang;
    const impressumHref = ctx.link(lang === "de" ? "www:impressum/" : "www:en/legal-notice/");
    const content = page.kind === "impressum" ? impressum(legal, lang) : privacy(legal, lang, impressumHref);
    const body = `${header(page.t, ctx, ctx.link(`www:${page.otherPath}`), { onHero: false })}
<main id="main" class="page"><div class="wrap">${content}</div></main>
${footer(page.t, ctx)}`;
    out.write(
      SITE,
      page.path,
      htmlDocument({
        lang,
        title: `${page.title} – FRAMEHALL`,
        canonical: out.absolute(SITE, page.path),
        alternates: [
          { lang: page.t.lang, href: out.absolute(SITE, page.path) },
          { lang: page.other.lang, href: out.absolute(SITE, page.otherPath) },
        ],
        ...linkAssets(out, from, assets),
        body,
      }),
    );
  }
}
