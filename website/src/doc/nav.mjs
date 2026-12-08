// The documentation site's pages and their order. Each Markdown file of the repository
// listed here becomes one page; links to it from any other page are rewritten to that page.
// Files not listed (docs/TASKS.md, for example) are linked on GitHub instead.
// `file` is relative to the repository root; `content/` files belong to the website itself.

export const NAV = [
  {
    title: "Start here",
    pages: [
      { slug: "", file: "website/content/doc/index.md", label: "Overview" },
      { slug: "quick-start/", file: "website/content/doc/quick-start.md", label: "Quick start" },
      { slug: "de/schnellstart/", file: "website/content/doc/de/schnellstart.md", label: "Schnellstart (Deutsch)", lang: "de" },
    ],
  },
  {
    title: "Install and run",
    pages: [
      { slug: "install/", file: "docs/INSTALLATION.md", label: "Installation" },
      { slug: "deployment/", file: "docs/DEPLOYMENT.md", label: "Deployment and configuration" },
      { slug: "installer/", file: "installer/README.md", label: "The installer" },
    ],
  },
  {
    title: "Library",
    pages: [
      { slug: "library/naming/", file: "docs/metadata/NAMING.md", label: "Naming your files" },
      { slug: "library/metadata/", file: "docs/metadata/PROVIDERS.md", label: "Metadata providers" },
      { slug: "library/search/", file: "docs/metadata/SEARCH.md", label: "Search" },
      { slug: "library/markers/", file: "docs/metadata/MARKERS.md", label: "Intro and credits markers" },
    ],
  },
  {
    title: "Apps",
    pages: [
      { slug: "apps/", file: "apple/README.md", label: "iPhone, iPad and Apple TV" },
      { slug: "apps/studio/", file: "studio/README.md", label: "Studio" },
    ],
  },
  {
    title: "Source Manager",
    pages: [
      { slug: "sources/", file: "docs/sources/PROVIDERS.md", label: "Providers" },
      { slug: "sources/mediathekview/", file: "docs/sources/MEDIATHEKVIEW.md", label: "MediathekView" },
      { slug: "sources/youtube/", file: "docs/sources/YOUTUBE.md", label: "YouTube" },
      { slug: "sources/downloads/", file: "docs/sources/DOWNLOADS.md", label: "Downloads" },
      { slug: "sources/subscriptions/", file: "docs/sources/SUBSCRIPTIONS.md", label: "Subscriptions" },
      { slug: "sources/provider-interface/", file: "docs/sources/PROVIDER_INTERFACE.md", label: "Provider interface" },
    ],
  },
  {
    title: "Security",
    pages: [
      { slug: "security/", file: "SECURITY.md", label: "Security policy" },
      { slug: "security/threat-model/", file: "docs/security/THREAT_MODEL.md", label: "Threat model" },
      { slug: "security/authentication/", file: "docs/security/AUTH_REQUIREMENTS.md", label: "Authentication requirements" },
      { slug: "security/ci/", file: "docs/security/SECURITY_CI.md", label: "Security checks in CI" },
    ],
  },
  {
    title: "Architecture",
    pages: [
      { slug: "architecture/", file: "docs/ARCHITECTURE.md", label: "Overview" },
      { slug: "architecture/core/", file: "core/README.md", label: "Core" },
      { slug: "architecture/database/", file: "docs/DATABASE.md", label: "Database" },
      { slug: "architecture/design-system/", file: "docs/design/DESIGN_SYSTEM.md", label: "Design system" },
      { slug: "architecture/glossary/", file: "docs/design/GLOSSARY.md", label: "Glossary" },
      { slug: "architecture/decisions/", file: "docs/DECISIONS.md", label: "Decision records", adr: true },
    ],
  },
  {
    title: "Contributing",
    pages: [
      { slug: "contributing/", file: "CONTRIBUTING.md", label: "How to contribute" },
      { slug: "contributing/development/", file: "docs/development/DEVELOPMENT.md", label: "Development setup" },
      { slug: "contributing/engineering-rules/", file: "docs/development/ENGINEERING_RULES.md", label: "Engineering rules" },
      { slug: "contributing/clean-development/", file: "docs/development/CLEAN_DEVELOPMENT_POLICY.md", label: "Clean development policy" },
      { slug: "contributing/testing/", file: "docs/testing/TEST_STRATEGY.md", label: "Test strategy" },
      { slug: "contributing/test-review/", file: "docs/testing/TEST_REVIEW_CHECKLIST.md", label: "Test review checklist" },
      { slug: "contributing/end-to-end/", file: "e2e/README.md", label: "End-to-end tests" },
      { slug: "contributing/code-of-conduct/", file: "CODE_OF_CONDUCT.md", label: "Code of conduct" },
    ],
  },
  {
    title: "Project",
    pages: [
      { slug: "roadmap/", file: "docs/ROADMAP.md", label: "Roadmap" },
      { slug: "changelog/", file: "CHANGELOG.md", label: "Changelog" },
    ],
  },
];

/** Repository files that live on the API site, by path there. */
export const API_PAGES = {
  "docs/API.md": "guide/",
  "docs/sources/API.md": "guide/sources/",
};
