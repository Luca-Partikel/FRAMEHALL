/**
 * The fake Core's libraries (docs/API.md, WP-B9) and Source Manager (docs/sources/API.md,
 * WP-S9). It models what Studio depends on: shapes, status codes, problem codes and the
 * states a scan, lookup or download goes through. Tests move those states on with the
 * helpers (`finishScan`, `finishTask`, `progress`, `finishDownload`, ...). A lookup finishes
 * on its first poll unless a test sets `holdTasks`.
 */

import { json, problem } from "./fake-http";

type Role = "superadmin" | "admin" | "user" | "child";

export interface MediaActor {
  username: string;
  role: Role;
  /** The password was confirmed in this session within the last 10 minutes. */
  recentPassword: boolean;
}

const NOW = "2026-12-08T09:30:00Z";
let nextId = 1;
const id = (kind: string) =>
  `00000000-0000-4000-8000-${kind.repeat(4)}${String(nextId++).padStart(8, "0")}`;

// Libraries ------------------------------------------------------------------------------

export type LibraryKind = "movies" | "shows" | "music" | "videos";

export interface FakeLibrary {
  id: string;
  name: string;
  kind: LibraryKind;
  language: string | null;
  roots: string[];
  itemCount: number;
  scan: {
    state: "idle" | "queued" | "running" | "failed";
    jobId: string | null;
    startedAt: string | null;
    finishedAt: string | null;
    error: string | null;
  };
  /** What the last scan found wrong with a folder (`root_problems`). */
  rootProblems?: FakeRootProblem[];
  /** Folders whose entries the next scan removes if they are still empty. */
  removeWhenEmpty?: string[];
}

export interface FakeRootProblem {
  path: string;
  problem: "empty" | "unavailable";
  items: number;
}

// Sources --------------------------------------------------------------------------------

type DownloadReason =
  | "own_storage"
  | "open_license"
  | "rights_basis"
  | "private_copy"
  | "provider_offers_no_download"
  | "drm_protected"
  | "unavailable"
  | "geo_blocked"
  | "not_yet_available"
  | "expired"
  | "rights_basis_required"
  | "private_copy_not_confirmed"
  | "not_permitted_by_operator";

export interface FakeProvider {
  id: string;
  name: string;
  description: string;
  capabilities: string[];
  enabled: boolean;
  config: Record<string, unknown> | null;
  schema: Record<string, unknown>;
  termsUrl: string | null;
  limitations: string[];
  attribution: string | null;
  rightsBases: string[];
  privateCopy: boolean;
  confirmedBy: string | null;
  confirmedAt: string | null;
}

export interface FakeItem {
  external_id: string;
  kind: "video" | "audio";
  title: string;
  description: string | null;
  duration_seconds: number | null;
  size_bytes: number | null;
  published_at: string | null;
  available_from: string | null;
  available_until: string | null;
  availability: "available" | "geo_blocked" | "unavailable";
  drm_protected: boolean;
  license: null;
  channel: string | null;
  series: string | null;
  private_copy_eligible: boolean;
}

export interface FakeTask {
  id: string;
  kind: "url" | "search" | "test" | "refresh";
  providerId: string;
  state: "queued" | "running" | "succeeded" | "failed";
  createdBy: string;
  errorCode: string | null;
  /** Core's reason for an `item_unavailable` failure (`sign_in_required`, ...). */
  errorReason: string | null;
  items: FakeItem[] | null;
  selfTest: { passed: boolean; checks: { name: string; passed: boolean; detail: string }[] } | null;
  refresh: { updated: boolean; entries: number | null; skipped_entries: number } | null;
}

export type DownloadState =
  "queued" | "running" | "paused" | "retry_scheduled" | "succeeded" | "failed" | "cancelled";

export interface FakeDownload {
  id: string;
  providerId: string;
  externalId: string;
  title: string;
  state: DownloadState;
  priority: "low" | "normal" | "high";
  destination: string;
  libraryId: string | null;
  relativePath: string | null;
  bytesDone: number;
  bytesTotal: number | null;
  failure: { code: string; reason: string | null; retryable: boolean } | null;
  rightsBasis: string | null;
  rightsRecordedBy: string | null;
  createdBy: string;
  subscriptionId: string | null;
  createdAt: string;
}

export interface FakeSubscriptionItem {
  id: string;
  externalId: string;
  title: string | null;
  publishedAt: string | null;
  position: number | null;
  state: "seen" | "wanted" | "unavailable" | "queued" | "skipped";
  skipReason: string | null;
  downloadId: string | null;
}

export interface FakeSubscription {
  id: string;
  providerId: string;
  kind: "playlist" | "channel" | "search";
  url: string | null;
  query: Record<string, unknown> | null;
  name: string;
  title: string | null;
  importMode: "all" | "new" | "future" | "selected";
  since: string | null;
  itemOrder: "listing" | "oldest_first" | "newest_first";
  intervalMinutes: number;
  maxEntries: number;
  destination: string | null;
  priority: "low" | "normal" | "high";
  filenameTemplate: string;
  rightsBasis: string | null;
  rightsRecordedBy: string | null;
  enabled: boolean;
  pausedReason: string | null;
  owner: string;
  checks: number;
  lastCheckedAt: string | null;
  lastError: string | null;
  checking: boolean;
  items: FakeSubscriptionItem[];
}

const MEDIATHEKVIEW_SCHEMA = {
  type: "object",
  additionalProperties: false,
  $defs: { Backend: { enum: ["filmlist", "mediathekviewweb"], type: "string" } },
  properties: {
    backend: { $ref: "#/$defs/Backend", default: "filmlist" },
    filmlist_url: { type: "string", default: "https://liste.mediathekview.de/Filmliste-akt.xz" },
    mediathekviewweb_url: { type: "string", default: "https://mediathekviewweb.de/" },
    allow_local_network: { type: "boolean", default: false },
    extra_ports: {
      type: "array",
      items: { type: "integer" },
      uniqueItems: true,
      maxItems: 20,
      default: [],
    },
    channels: {
      type: "array",
      items: { type: "string" },
      uniqueItems: true,
      maxItems: 100,
      default: [],
    },
    refresh_interval_hours: { type: "integer", minimum: 1, maximum: 168, default: 6 },
    page_size: { type: "integer", minimum: 1, maximum: 200, default: 50 },
    server_country: { anyOf: [{ type: "string" }, { type: "null" }], default: null },
    max_file_size_mib: { type: "integer", minimum: 1, maximum: 2097152, default: 51200 },
  },
};

const YOUTUBE_SCHEMA = {
  type: "object",
  additionalProperties: false,
  properties: {
    page_size: { type: "integer", minimum: 1, maximum: 200, default: 50 },
    max_height: { type: "integer", minimum: 144, maximum: 4320, default: 1080 },
    max_file_size_mib: { type: "integer", minimum: 1, maximum: 2097152, default: 51200 },
  },
};

const DIRECT_SCHEMA = {
  type: "object",
  additionalProperties: false,
  properties: {
    allow_local_network: { type: "boolean", default: false },
    extra_ports: {
      type: "array",
      items: { type: "integer" },
      uniqueItems: true,
      maxItems: 20,
      default: [],
    },
    max_file_size_mib: { type: "integer", minimum: 1, maximum: 2097152, default: 51200 },
  },
};

/** Channels whose programmes may be copied privately (owner decision, PROVIDERS.md). */
const PRIVATE_COPY_CHANNELS = new Set(["ARD", "ZDF", "ARTE.DE", "3Sat"]);

// Titles and their metadata matches ------------------------------------------------------

export type MetadataState = "unmatched" | "matched" | "needs_confirmation" | "manual";

export interface FakeCandidate {
  provider: "tmdb" | "tvmaze";
  provider_id: string;
  media_type: "movie" | "show";
  title: string;
  original_title: string | null;
  year: number | null;
  overview: string | null;
  score: number;
}

/** A movie or a show of a library, as the metadata matching sees it. */
export interface FakeTitle {
  id: string;
  libraryId: string;
  kind: "movie" | "show";
  title: string;
  year: number | null;
  metadataState: MetadataState;
  provider: "tmdb" | "tvmaze" | null;
  providerId: string | null;
  candidates: FakeCandidate[];
  hasPoster: boolean;
}

/** A match job: it applies its entry on the first poll unless a test holds jobs. */
export interface FakeMatchJob {
  id: string;
  titleId: string;
  provider: "tmdb" | "tvmaze";
  providerId: string;
  state: "queued" | "succeeded" | "failed";
}

export function candidate(
  title: string,
  providerId: string,
  extra: Partial<FakeCandidate> = {},
): FakeCandidate {
  return {
    provider: "tmdb",
    provider_id: providerId,
    media_type: "movie",
    title,
    original_title: null,
    year: null,
    overview: null,
    score: 0.6,
    ...extra,
  };
}

export class FakeMedia {
  /** The server's media folders (`FRAMEHALL_MEDIA_ROOTS`). */
  mediaRoots: string[] = ["/srv/framehall/media"];
  /** Every folder below the media folders, by path. */
  folders = new Set<string>([
    "/srv/framehall/media",
    "/srv/framehall/media/Filme",
    "/srv/framehall/media/Filme/Klassiker",
    "/srv/framehall/media/Serien",
    "/srv/framehall/media/Musik",
    "/srv/framehall/media/YouTube",
    "/srv/framehall/media/Mediathek",
  ]);
  libraries: FakeLibrary[] = [];
  /** Movies and shows, for matching. */
  titles: FakeTitle[] = [];
  /** `FRAMEHALL_METADATA_PROVIDERS` that have what they need (a TMDB key). */
  metadataProviders: ("tmdb" | "tvmaze")[] = ["tmdb", "tvmaze"];
  matchJobs: FakeMatchJob[] = [];
  /** Match jobs finish on their first poll unless a test holds them. */
  holdJobs = false;
  /** What a manual search at the providers finds, for any text. */
  searchResults: FakeCandidate[] = [];

  /** The downloads folder (never a library) and the import roots. */
  downloadsFolder = "/srv/framehall/downloads";
  importRoots: string[] = ["/srv/framehall/media/YouTube", "/srv/framehall/media/Mediathek"];
  providers: FakeProvider[] = [
    {
      id: "direct-url",
      name: "Direct URL",
      description: "Single video or audio files served over HTTP or HTTPS.",
      capabilities: ["download", "resolve_item"],
      enabled: true,
      config: null,
      schema: DIRECT_SCHEMA,
      termsUrl: null,
      limitations: [
        "Single files only; no web pages, playlists or streaming manifests.",
        "Downloads need a rights basis recorded for the source.",
        "No logins, cookies or proxies.",
      ],
      attribution: null,
      rightsBases: ["rights_holder", "written_permission"],
      privateCopy: false,
      confirmedBy: null,
      confirmedAt: null,
    },
    {
      id: "mediathekview",
      name: "MediathekView",
      description:
        "Programmes of the public broadcasters (ARD, ZDF, ARTE, 3sat, ORF, SRF and others) from the MediathekView film list: search, subscriptions and links; private copies after the administrator's confirmation.",
      capabilities: ["download", "external_link", "list_formats", "monitor", "search", "subtitles"],
      enabled: true,
      config: null,
      schema: MEDIATHEKVIEW_SCHEMA,
      termsUrl: "https://mediathekview.de/",
      limitations: [
        "Takes no URLs; items are found by searching the film list.",
        "Private copies only for ARD, ZDF, ARTE and 3sat, and only after the administrator confirmed private use.",
      ],
      attribution: "Film list: MediathekView (https://mediathekview.de)",
      rightsBases: [],
      privateCopy: true,
      confirmedBy: null,
      confirmedAt: null,
    },
    {
      id: "youtube",
      name: "YouTube",
      description: "Videos, playlists and channels on YouTube, read with yt-dlp.",
      capabilities: [
        "download",
        "external_link",
        "list_channel",
        "list_formats",
        "list_playlist",
        "monitor",
        "resolve_item",
        "subtitles",
      ],
      enabled: false,
      config: null,
      schema: YOUTUBE_SCHEMA,
      termsUrl: "https://www.youtube.com/static?template=terms",
      limitations: [
        "Downloads only with a rights basis recorded for the source (own uploads or written permission); YouTube's terms forbid other downloads.",
        "No logins or cookies: private, members-only and age-restricted videos stay unavailable; geo-blocking is never bypassed.",
      ],
      attribution: null,
      rightsBases: ["rights_holder", "written_permission"],
      privateCopy: false,
      confirmedBy: null,
      confirmedAt: null,
    },
  ];
  tasks: FakeTask[] = [];
  /** Lookups finish on the first poll unless a test holds them. */
  holdTasks = false;
  /** Items a search for any text finds in the MediathekView film list. */
  filmList: FakeItem[] = [
    item("mvw:tatort-1", "Tatort: Borowski und der Schatten", {
      channel: "ARD",
      series: "Tatort",
      duration_seconds: 5340,
      size_bytes: 1_800_000_000,
      private_copy_eligible: true,
    }),
    item("mvw:kika-1", "Die Sendung mit der Maus", {
      channel: "KiKA",
      series: "Die Sendung mit der Maus",
      duration_seconds: 1800,
      private_copy_eligible: false,
    }),
  ];
  downloads: FakeDownload[] = [];
  subscriptions: FakeSubscription[] = [];

  // Test helpers --------------------------------------------------------------------------

  addLibrary(init: Partial<FakeLibrary> & { name: string; roots: string[] }): FakeLibrary {
    const library: FakeLibrary = {
      id: id("5"),
      kind: "movies",
      language: null,
      itemCount: 0,
      scan: { state: "idle", jobId: null, startedAt: null, finishedAt: NOW, error: null },
      ...init,
    };
    this.libraries.push(library);
    return library;
  }

  /** Ends a library's scan: with `items` found, or failed with `error`. */
  finishScan(libraryId: string, result: { items?: number; error?: string } = {}) {
    const library = this.libraries.find((l) => l.id === libraryId);
    if (!library) throw new Error("no such library");
    library.scan = {
      ...library.scan,
      state: result.error ? "failed" : "idle",
      finishedAt: NOW,
      error: result.error ?? null,
    };
    if (result.items !== undefined) library.itemCount = result.items;
    // A marked folder that is still empty loses its entries, once.
    const removed = (library.rootProblems ?? []).filter(
      (entry) => entry.problem === "empty" && library.removeWhenEmpty?.includes(entry.path),
    );
    library.itemCount = Math.max(
      0,
      library.itemCount - removed.reduce((sum, entry) => sum + entry.items, 0),
    );
    library.rootProblems = (library.rootProblems ?? []).filter((entry) => !removed.includes(entry));
    library.removeWhenEmpty = [];
  }

  provider(providerId: string): FakeProvider {
    const provider = this.providers.find((p) => p.id === providerId);
    if (!provider) throw new Error("no such provider");
    return provider;
  }

  /** Ends a lookup, test or refresh: with its items, or failed with `errorCode`. */
  finishTask(taskId: string, errorCode?: string, errorReason?: string) {
    const task = this.tasks.find((t) => t.id === taskId);
    if (!task) throw new Error("no such task");
    task.state = errorCode ? "failed" : "succeeded";
    task.errorCode = errorCode ?? null;
    task.errorReason = errorReason ?? null;
  }

  progress(downloadId: string, done: number, total: number | null) {
    const download = this.download(downloadId);
    download.state = "running";
    download.bytesDone = done;
    download.bytesTotal = total;
  }

  finishDownload(downloadId: string, failure?: { code: string; reason?: string }) {
    const download = this.download(downloadId);
    if (failure) {
      download.state = "failed";
      download.failure = { code: failure.code, reason: failure.reason ?? null, retryable: true };
      return;
    }
    download.state = "succeeded";
    download.bytesDone = download.bytesTotal ?? 1_000_000;
    download.relativePath = `${download.title}.mp4`;
  }

  addTitle(init: Partial<FakeTitle> & { libraryId: string; title: string }): FakeTitle {
    const title: FakeTitle = {
      id: id("3"),
      kind: "movie",
      year: null,
      metadataState: "unmatched",
      provider: null,
      providerId: null,
      candidates: [],
      hasPoster: false,
      ...init,
    };
    this.titles.push(title);
    return title;
  }

  addSubscription(init: Partial<FakeSubscription> & { name: string }): FakeSubscription {
    const subscription: FakeSubscription = {
      id: id("8"),
      providerId: "youtube",
      kind: "playlist",
      url: "https://www.youtube.com/playlist?list=PLlectures",
      query: null,
      title: null,
      importMode: "new",
      since: "2026-12-01",
      itemOrder: "listing",
      intervalMinutes: 360,
      maxEntries: 1000,
      // Core stores null for the downloads folder.
      destination: null,
      priority: "normal",
      filenameTemplate: "{title} [{id}]",
      rightsBasis: null,
      rightsRecordedBy: null,
      enabled: true,
      pausedReason: null,
      owner: "anna",
      checks: 0,
      lastCheckedAt: null,
      lastError: null,
      checking: false,
      items: [],
      ...init,
    };
    this.subscriptions.push(subscription);
    return subscription;
  }

  // Requests ------------------------------------------------------------------------------

  /** Answers a library or Source Manager request, or `undefined` for any other path. */
  handle(
    actor: MediaActor,
    method: string,
    url: URL,
    body: Record<string, unknown>,
  ): Response | undefined {
    const path = url.pathname;
    if (path.startsWith("/api/v1/libraries")) return this.libraryRequest(actor, method, url, body);
    if (path.startsWith("/api/v1/sources/")) return this.sourcesRequest(actor, method, url, body);
    if (path.startsWith("/api/v1/items")) return this.itemsRequest(actor, method, url, body);
    if (path.startsWith("/api/v1/jobs/")) return this.jobRequest(actor, method, url);
    return undefined;
  }

  // Titles and matches --------------------------------------------------------------------

  private itemsRequest(
    actor: MediaActor,
    method: string,
    url: URL,
    body: Record<string, unknown>,
  ): Response {
    const manage = actor.role === "superadmin" || actor.role === "admin";
    const path = url.pathname;
    if (method === "GET" && path === "/api/v1/items") {
      const params = url.searchParams;
      const libraryId = params.get("library_id");
      const kinds = params.getAll("kind");
      const states = params.getAll("metadata_state");
      const items = this.titles
        .filter(
          (title) =>
            (libraryId === null || title.libraryId === libraryId) &&
            (kinds.length === 0 || kinds.includes(title.kind)) &&
            (states.length === 0 || states.includes(title.metadataState)),
        )
        .sort((a, b) => a.title.localeCompare(b.title))
        .map((title) => this.itemSummary(title));
      return json({ items, next_cursor: null });
    }
    const match = /^\/api\/v1\/items\/([^/]+)\/(match-candidates|match-search|match)$/.exec(path);
    const title = this.titles.find((entry) => entry.id === match?.[1]);
    if (!match) return problem(404, "not_found");
    if (!manage) return problem(403, "permission_denied");
    if (!title) return problem(404, "item_not_found");
    if (method === "GET" && match[2] === "match-candidates") {
      return json({
        metadata_state: title.metadataState,
        provider: title.provider,
        provider_id: title.providerId,
        candidates: title.candidates,
      });
    }
    if (method === "GET" && match[2] === "match-search") {
      if (this.metadataProviders.length === 0) return problem(409, "metadata_providers_disabled");
      const text = (url.searchParams.get("q") ?? "").trim().toLowerCase();
      if (!text) return problem(422, "query_blank");
      const year = url.searchParams.get("year");
      return json({
        metadata_state: title.metadataState,
        provider: title.provider,
        provider_id: title.providerId,
        candidates: this.searchResults.filter(
          (entry) =>
            entry.media_type === title.kind &&
            entry.title.toLowerCase().includes(text) &&
            (year === null || entry.year === Number(year)),
        ),
      });
    }
    if (method === "POST" && match[2] === "match") {
      const provider = body.provider;
      const providerId = body.provider_id;
      if (
        (provider !== "tmdb" && provider !== "tvmaze") ||
        typeof providerId !== "string" ||
        !/^[0-9]{1,12}$/.test(providerId)
      ) {
        return problem(422, "validation_error", { errors: [] });
      }
      if (this.metadataProviders.length === 0) return problem(409, "metadata_providers_disabled");
      if (
        !this.metadataProviders.includes(provider) ||
        (provider === "tvmaze" && title.kind !== "show")
      ) {
        return problem(422, "metadata_provider_unsupported");
      }
      if (this.matchJobs.some((job) => job.titleId === title.id && job.state === "queued")) {
        return problem(409, "metadata_match_in_progress");
      }
      const job: FakeMatchJob = {
        id: id("4"),
        titleId: title.id,
        provider,
        providerId,
        state: "queued",
      };
      this.matchJobs.push(job);
      return json({ job_id: job.id }, 202);
    }
    return problem(405, "method_not_allowed");
  }

  /** Applies a match job's entry, as the metadata job does. */
  finishMatchJob(jobId: string, failed = false) {
    const job = this.matchJobs.find((entry) => entry.id === jobId);
    if (!job) throw new Error("no such job");
    const title = this.titles.find((entry) => entry.id === job.titleId);
    if (!title) throw new Error("no such title");
    job.state = failed ? "failed" : "succeeded";
    if (failed) return;
    const picked = [...title.candidates, ...this.searchResults].find(
      (entry) => entry.provider === job.provider && entry.provider_id === job.providerId,
    );
    title.metadataState = "matched";
    title.provider = job.provider;
    title.providerId = job.providerId;
    title.candidates = [];
    title.hasPoster = true;
    if (picked) title.title = picked.title;
  }

  private jobRequest(actor: MediaActor, method: string, url: URL): Response {
    const manage = actor.role === "superadmin" || actor.role === "admin";
    if (!manage) return problem(403, "permission_denied");
    const jobId = url.pathname.split("/").pop() ?? "";
    const job = this.matchJobs.find((entry) => entry.id === jobId);
    if (method !== "GET") return problem(405, "method_not_allowed");
    if (!job) return problem(404, "job_not_found");
    if (!this.holdJobs && job.state === "queued") this.finishMatchJob(job.id);
    const done = job.state !== "queued";
    return json({
      id: job.id,
      type: "library.metadata",
      queue: "metadata",
      state: job.state,
      priority: 0,
      attempts: done ? 1 : 0,
      max_attempts: 3,
      references: { item_id: job.titleId },
      progress: null,
      error: job.state === "failed" ? { code: "provider_unavailable", message: null } : null,
      cancellable: !done,
      periodic: false,
      cancel_requested: false,
      pause_requested: false,
      worker: null,
      created_by_user_id: null,
      created_at: NOW,
      updated_at: NOW,
      run_after: NOW,
      started_at: done ? NOW : null,
      finished_at: done ? NOW : null,
      events: [],
    });
  }

  private itemSummary(title: FakeTitle) {
    return {
      id: title.id,
      library_id: title.libraryId,
      kind: title.kind,
      title: title.title,
      sort_title: title.title,
      year: title.year,
      parent_id: null,
      show_id: null,
      season_number: null,
      episode_number: null,
      episode_number_end: null,
      disc_number: null,
      track_number: null,
      age_rating: null,
      duration_seconds: null,
      artwork: {
        poster: title.hasPoster ? `/api/v1/items/${title.id}/artwork/poster?v=1` : null,
        backdrop: null,
        logo: null,
        thumb: null,
      },
      progress: null,
      on_watchlist: false,
      child_count: title.kind === "show" ? 1 : null,
      unwatched_count: null,
      added_at: NOW,
      metadata_state: title.metadataState,
    };
  }

  private libraryRequest(
    actor: MediaActor,
    method: string,
    url: URL,
    body: Record<string, unknown>,
  ): Response {
    const path = url.pathname;
    const manage = actor.role === "superadmin" || actor.role === "admin";
    if (method === "GET" && path === "/api/v1/libraries") {
      return json([...this.libraries].sort(byName).map((l) => this.libraryOut(l, manage)));
    }
    if (method === "GET" && path === "/api/v1/libraries/folders") {
      if (!manage) return problem(403, "permission_denied");
      return this.folderPage(url.searchParams.get("path"));
    }
    if (method === "POST" && path === "/api/v1/libraries") {
      if (!manage) return problem(403, "permission_denied");
      return this.createLibrary(body);
    }
    const match =
      /^\/api\/v1\/libraries\/([^/]+)(\/scan|\/metadata\/refresh|\/remove-empty-roots)?$/.exec(
        path,
      );
    const library = this.libraries.find((l) => l.id === match?.[1]);
    if (!match || !library) return problem(404, "library_not_found");
    if (method === "GET" && !match[2]) return json(this.libraryOut(library, manage));
    if (!manage) return problem(403, "permission_denied");
    if (method === "POST" && match[2] === "/scan") {
      if (library.scan.state !== "queued" && library.scan.state !== "running") {
        library.scan = { ...library.scan, state: "queued", jobId: id("6"), error: null };
      }
      return json({ job_id: library.scan.jobId }, 202);
    }
    if (method === "POST" && match[2] === "/remove-empty-roots") {
      const roots = Array.isArray(body.roots) ? body.roots : [];
      if (roots.length === 0 || roots.length > 50) {
        return problem(422, "validation_error", { errors: [] });
      }
      if (roots.some((root) => typeof root !== "string" || !library.roots.includes(root))) {
        return problem(422, "not_a_library_root");
      }
      if (!actor.recentPassword) return problem(403, "reauthentication_required");
      library.removeWhenEmpty = [...(library.removeWhenEmpty ?? []), ...(roots as string[])];
      if (library.scan.state !== "queued" && library.scan.state !== "running") {
        library.scan = { ...library.scan, state: "queued", jobId: id("6"), error: null };
      }
      return json({ job_id: library.scan.jobId }, 202);
    }
    if (method === "POST" && match[2] === "/metadata/refresh") {
      if (library.kind === "music") return problem(422, "item_not_matchable");
      return json({ job_id: id("6") }, 202);
    }
    if (method === "PATCH") return this.updateLibrary(actor, library, body);
    if (method === "DELETE") {
      if (!actor.recentPassword) return problem(403, "reauthentication_required");
      this.libraries = this.libraries.filter((l) => l !== library);
      return new Response(null, { status: 204 });
    }
    return problem(405, "method_not_allowed");
  }

  private libraryOut(library: FakeLibrary, manage: boolean) {
    return {
      id: library.id,
      name: library.name,
      kind: library.kind,
      language: library.language,
      item_count: library.itemCount,
      scan: {
        state: library.scan.state,
        job_id: library.scan.jobId,
        started_at: library.scan.startedAt,
        finished_at: library.scan.finishedAt,
        error: library.scan.error,
      },
      roots: manage ? library.roots : null,
      root_problems: manage ? (library.rootProblems ?? []) : null,
      created_at: NOW,
      updated_at: NOW,
    };
  }

  private folderPage(path: string | null): Response {
    if (path === null) {
      return json({
        path: null,
        parent: null,
        folders: this.mediaRoots.map((root) => ({ name: root, path: root })),
        next_cursor: null,
      });
    }
    if (!this.folders.has(path)) return problem(422, "invalid_library_root");
    const children = [...this.folders]
      .filter((folder) => parentOf(folder) === path)
      .sort((a, b) => a.localeCompare(b))
      .map((folder) => ({ name: folder.slice(path.length + 1), path: folder }));
    return json({
      path,
      parent: this.mediaRoots.includes(path) ? null : parentOf(path),
      folders: children,
      next_cursor: null,
    });
  }

  private checkLibrary(
    body: Record<string, unknown>,
    current: FakeLibrary | null,
  ): Response | { name?: string; roots?: string[]; language?: string | null } {
    const out: { name?: string; roots?: string[]; language?: string | null } = {};
    if ("name" in body && body.name !== null) {
      const name = typeof body.name === "string" ? body.name.trim() : "";
      if (!name || name.length > 100) {
        return problem(422, "validation_error", {
          errors: [{ field: "name", message: "String should have at least 1 character" }],
        });
      }
      const taken = this.libraries.some(
        (l) => l !== current && l.name.toLowerCase() === name.toLowerCase(),
      );
      if (taken) return problem(409, "library_name_taken");
      out.name = name;
    }
    if ("language" in body) {
      const language = body.language;
      if (language !== null && (typeof language !== "string" || !/^[a-z]{2,3}$/.test(language))) {
        return problem(422, "validation_error", { errors: [{ field: "language", message: "" }] });
      }
      out.language = language;
    }
    if ("roots" in body && body.roots !== null) {
      const roots = Array.isArray(body.roots) ? body.roots.map(String) : [];
      if (roots.length === 0) return problem(422, "validation_error", { errors: [] });
      for (const root of roots) {
        if (!this.folders.has(root)) return problem(422, "invalid_library_root");
        const others = this.libraries.filter((l) => l !== current).flatMap((l) => l.roots);
        if (others.some((other) => overlaps(other, root))) {
          return problem(409, "library_root_in_use");
        }
      }
      out.roots = roots;
    }
    return out;
  }

  private createLibrary(body: Record<string, unknown>): Response {
    const checked = this.checkLibrary(body, null);
    if (checked instanceof Response) return checked;
    if (!checked.name || !checked.roots) return problem(422, "validation_error", { errors: [] });
    const kind = body.kind as LibraryKind;
    if (!["movies", "shows", "music", "videos"].includes(kind)) {
      return problem(422, "validation_error", { errors: [{ field: "kind", message: "" }] });
    }
    const library = this.addLibrary({
      name: checked.name,
      kind,
      language: checked.language ?? null,
      roots: checked.roots,
      scan: { state: "queued", jobId: id("6"), startedAt: null, finishedAt: null, error: null },
    });
    return json(this.libraryOut(library, true), 201);
  }

  private updateLibrary(
    actor: MediaActor,
    library: FakeLibrary,
    body: Record<string, unknown>,
  ): Response {
    const checked = this.checkLibrary(body, library);
    if (checked instanceof Response) return checked;
    const removed = checked.roots && library.roots.some((root) => !checked.roots?.includes(root));
    if (removed && !actor.recentPassword) return problem(403, "reauthentication_required");
    if (checked.name !== undefined) library.name = checked.name;
    if (checked.language !== undefined) library.language = checked.language;
    if (checked.roots) {
      const added = checked.roots.some((root) => !library.roots.includes(root));
      library.roots = checked.roots;
      if (added) library.scan = { ...library.scan, state: "queued", jobId: id("6") };
    }
    return json(this.libraryOut(library, true));
  }

  // Source Manager ------------------------------------------------------------------------

  private sourcesRequest(
    actor: MediaActor,
    method: string,
    url: URL,
    body: Record<string, unknown>,
  ): Response {
    if (actor.role !== "superadmin" && actor.role !== "admin") {
      return problem(403, "permission_denied");
    }
    const path = url.pathname.slice("/api/v1/sources".length);
    const key = `${method} ${path}`;

    if (key === "GET /providers") {
      return json(this.providers.map((provider) => this.providerOut(provider)));
    }
    const provider = /^(GET|PUT|POST|DELETE) \/providers\/([^/]+)(\/[a-z-]+)?$/.exec(key);
    if (provider?.[2])
      return this.providerRequest(actor, provider[1], provider[2], provider[3], body);

    if (key === "POST /lookups") return this.lookup(actor, body);
    const task = /^GET \/tasks\/([^/]+)$/.exec(key);
    if (task?.[1]) return this.taskRequest(task[1]);
    if (key === "GET /destinations") return json(this.destinations());

    if (key === "GET /downloads") {
      const states = url.searchParams.getAll("state");
      const items = this.downloads
        .filter((d) => states.length === 0 || states.includes(d.state))
        .reverse()
        .map((d) => this.downloadOut(d));
      return json({ items, next_cursor: null });
    }
    if (key === "POST /downloads") return this.createDownload(actor, body);
    const download = /^(GET|POST) \/downloads\/([^/]+)(?:\/(pause|resume|cancel|retry))?$/.exec(
      key,
    );
    if (download?.[2]) return this.downloadRequest(download[2], download[3]);

    if (key === "GET /subscriptions") {
      return json({
        items: [...this.subscriptions].reverse().map((s) => this.subscriptionOut(s)),
        next_cursor: null,
      });
    }
    if (key === "POST /subscriptions") return this.createSubscription(actor, body);
    const subscription =
      /^(GET|PATCH|DELETE|POST) \/subscriptions\/([^/]+)(?:\/(check|items)(?:\/([^/]+)\/(select|skip))?)?$/.exec(
        key,
      );
    if (subscription?.[2]) {
      return this.subscriptionRequest(actor, subscription, url, body);
    }
    return problem(404, "not_found");
  }

  private providerOut(provider: FakeProvider) {
    return {
      id: provider.id,
      name: provider.name,
      description: provider.description,
      capabilities: provider.capabilities,
      enabled: provider.enabled,
      configured: provider.config !== null,
      config: provider.config,
      config_schema: provider.schema,
      terms_url: provider.termsUrl,
      limitations: provider.limitations,
      attribution: provider.attribution,
      downloads: {
        own_storage: false,
        open_licenses: [],
        rights_bases: provider.rightsBases,
        private_copy: provider.privateCopy,
      },
      private_copy: provider.privateCopy
        ? {
            confirmed: provider.confirmedAt !== null,
            confirmed_by: provider.confirmedBy,
            confirmed_at: provider.confirmedAt,
            server_country: (provider.config?.server_country as string | undefined) ?? null,
          }
        : null,
    };
  }

  private providerRequest(
    actor: MediaActor,
    method: string | undefined,
    providerId: string,
    action: string | undefined,
    body: Record<string, unknown>,
  ): Response {
    const provider = this.providers.find((p) => p.id === providerId);
    if (!provider) return problem(404, "unknown_provider");
    const superadmin = actor.role === "superadmin";
    switch (`${method ?? ""} ${action ?? ""}`) {
      case "GET ":
        return json(this.providerOut(provider));
      case "PUT /config": {
        if (!superadmin) return problem(403, "permission_denied");
        if (!actor.recentPassword) return problem(403, "reauthentication_required");
        const known = Object.keys((provider.schema.properties as object | undefined) ?? {});
        const unknown = Object.keys(body).filter((key) => !known.includes(key));
        if (unknown.length > 0) {
          return problem(422, "invalid_provider_config", {
            config_errors: unknown.map((field) => ({
              field,
              message: "Extra inputs are not permitted",
            })),
          });
        }
        const country = body.server_country;
        if (
          country !== undefined &&
          country !== null &&
          (typeof country !== "string" || !/^[A-Z]{2}$/.test(country))
        ) {
          return problem(422, "invalid_provider_config", {
            config_errors: [{ field: "server_country", message: "must be an ISO 3166-1 code" }],
          });
        }
        const before = provider.config?.server_country ?? null;
        provider.config = { ...body };
        if ((country ?? null) !== before) {
          provider.confirmedAt = null;
          provider.confirmedBy = null;
        }
        return json(this.providerOut(provider));
      }
      case "POST /enable":
        if (!superadmin) return problem(403, "permission_denied");
        if (!actor.recentPassword) return problem(403, "reauthentication_required");
        provider.enabled = true;
        return json(this.providerOut(provider));
      case "POST /disable":
        if (!superadmin) return problem(403, "permission_denied");
        provider.enabled = false;
        return json(this.providerOut(provider));
      case "POST /private-copy":
      case "DELETE /private-copy":
        if (!superadmin) return problem(403, "permission_denied");
        if (!actor.recentPassword) return problem(403, "reauthentication_required");
        if (!provider.privateCopy) return problem(409, "private_copy_not_offered");
        if (method === "DELETE") {
          provider.confirmedAt = null;
          provider.confirmedBy = null;
          return json(this.providerOut(provider));
        }
        if (body.private_use !== true) return problem(422, "validation_error", { errors: [] });
        if (!provider.config?.server_country) {
          return problem(422, "invalid_provider_config", {
            config_errors: [{ field: "server_country", message: "required" }],
          });
        }
        provider.confirmedAt = NOW;
        provider.confirmedBy = actor.username;
        return json(this.providerOut(provider));
      case "POST /test":
        return json(
          this.taskOut(
            this.newTask(actor, "test", provider.id, {
              selfTest: {
                passed: true,
                checks: [{ name: "reachable", passed: true, detail: "" }],
              },
            }),
          ),
          202,
        );
      case "POST /refresh":
        if (!provider.capabilities.includes("search")) {
          return problem(409, "capability_not_supported");
        }
        return json(
          this.taskOut(
            this.newTask(actor, "refresh", provider.id, {
              refresh: { updated: true, entries: 712_345, skipped_entries: 0 },
            }),
          ),
          202,
        );
    }
    return problem(405, "method_not_allowed");
  }

  private newTask(
    actor: MediaActor,
    kind: FakeTask["kind"],
    providerId: string,
    extra: Partial<FakeTask> = {},
  ): FakeTask {
    const task: FakeTask = {
      id: id("7"),
      kind,
      providerId,
      state: "queued",
      createdBy: actor.username,
      errorCode: null,
      errorReason: null,
      items: null,
      selfTest: null,
      refresh: null,
      ...extra,
    };
    this.tasks.push(task);
    return task;
  }

  private lookup(actor: MediaActor, body: Record<string, unknown>): Response {
    const unfinished = this.tasks.filter(
      (t) => t.createdBy === actor.username && (t.state === "queued" || t.state === "running"),
    );
    if (unfinished.length >= 5) return problem(429, "too_many_lookups");
    if (body.kind === "url") {
      const raw = typeof body.url === "string" ? body.url.trim() : "";
      let parsed: URL;
      try {
        parsed = new URL(raw);
      } catch {
        return problem(422, "url_rejected", { reason: "invalid_url" });
      }
      if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
        return problem(422, "url_rejected", { reason: "scheme_not_allowed" });
      }
      const youtube = /(^|\.)(youtube\.com|youtu\.be)$/.test(parsed.hostname);
      const provider = this.provider(youtube ? "youtube" : "direct-url");
      if (!youtube && !/\.(mp4|mkv|mp3|m4a|webm)$/i.test(parsed.pathname)) {
        return problem(422, "no_provider_for_url");
      }
      if (!provider.enabled) {
        return problem(409, "provider_disabled", { provider_id: provider.id });
      }
      const title = youtube
        ? "Building a cabin, part 1"
        : decodeURIComponent(parsed.pathname.split("/").pop() ?? "");
      return json(
        this.taskOut(
          this.newTask(actor, "url", provider.id, {
            items: [
              item(youtube ? "yt:cabin1" : raw, title, {
                channel: youtube ? "Anna builds" : null,
                duration_seconds: 754,
                size_bytes: youtube ? null : 734_003_200,
              }),
            ],
          }),
        ),
        202,
      );
    }
    if (body.kind === "search") {
      const provider = this.providers.find((p) => p.id === body.provider_id);
      if (!provider) return problem(404, "unknown_provider");
      if (!provider.capabilities.includes("search")) {
        return problem(409, "capability_not_supported");
      }
      if (!provider.enabled) {
        return problem(409, "provider_disabled", { provider_id: provider.id });
      }
      const query = (body.query ?? {}) as Record<string, unknown>;
      const text = typeof query.text === "string" ? query.text.toLowerCase() : "";
      const channel = typeof query.channel === "string" ? query.channel : null;
      const items = this.filmList.filter(
        (found) =>
          found.title.toLowerCase().includes(text) &&
          (channel === null || found.channel === channel),
      );
      return json(this.taskOut(this.newTask(actor, "search", provider.id, { items })), 202);
    }
    return problem(422, "validation_error", { errors: [] });
  }

  private taskRequest(taskId: string): Response {
    const task = this.tasks.find((t) => t.id === taskId);
    if (!task) return problem(404, "task_not_found");
    if (!this.holdTasks && (task.state === "queued" || task.state === "running")) {
      task.state = "succeeded";
    }
    return json(this.taskOut(task));
  }

  private checkFor(
    task: FakeTask,
    found: FakeItem,
  ): { permitted: boolean; reason: DownloadReason } {
    const provider = this.provider(task.providerId);
    if (found.drm_protected) return { permitted: false, reason: "drm_protected" };
    if (found.availability === "geo_blocked") return { permitted: false, reason: "geo_blocked" };
    if (found.availability === "unavailable") return { permitted: false, reason: "unavailable" };
    if (provider.privateCopy) {
      if (!found.private_copy_eligible || !PRIVATE_COPY_CHANNELS.has(found.channel ?? "")) {
        return { permitted: false, reason: "provider_offers_no_download" };
      }
      return provider.confirmedAt
        ? { permitted: true, reason: "private_copy" }
        : { permitted: false, reason: "private_copy_not_confirmed" };
    }
    return { permitted: false, reason: "rights_basis_required" };
  }

  private taskOut(task: FakeTask) {
    const done = task.state === "succeeded";
    return {
      id: task.id,
      kind: task.kind,
      provider_id: task.providerId,
      state: task.state,
      created_at: NOW,
      created_by: task.createdBy,
      error:
        task.state === "failed"
          ? {
              code: task.errorCode ?? "internal_error",
              reason: task.errorReason,
            }
          : null,
      items:
        done && task.items
          ? task.items.map((found) => ({ ...found, download: this.checkFor(task, found) }))
          : null,
      next_cursor: null,
      total: done && task.items ? task.items.length : null,
      self_test: done ? task.selfTest : null,
      refresh: done ? task.refresh : null,
    };
  }

  destinations() {
    return [
      {
        path: this.downloadsFolder,
        kind: "downloads" as const,
        library_id: null,
        library_name: null,
        usable: true,
        problem: null,
      },
      ...this.importRoots.map((root) => {
        const library = this.libraries.find((l) => l.roots.includes(root));
        return {
          path: root,
          kind: "library" as const,
          library_id: library?.id ?? null,
          library_name: library?.name ?? null,
          usable: Boolean(library),
          problem: library ? null : "no_library",
        };
      }),
    ];
  }

  /**
   * Core's check_destination: `null` (or left out) is the downloads folder; anything else
   * must be a configured import root, so the downloads folder's own path is refused too.
   */
  private checkDestination(
    requested: unknown,
  ): { root: string; libraryId: string | null } | Response {
    if (requested === undefined || requested === null) {
      return { root: this.downloadsFolder, libraryId: null };
    }
    const target = this.destinations().find((d) => d.kind === "library" && d.path === requested);
    if (!target) return problem(422, "invalid_destination", { reason: "not_configured" });
    if (!target.usable) return problem(422, "invalid_destination", { reason: target.problem });
    return { root: target.path, libraryId: target.library_id };
  }

  private download(downloadId: string): FakeDownload {
    const download = this.downloads.find((d) => d.id === downloadId);
    if (!download) throw new Error("no such download");
    return download;
  }

  private createDownload(actor: MediaActor, body: Record<string, unknown>): Response {
    const task = this.tasks.find((t) => t.id === body.task_id);
    if (!task) return problem(404, "task_not_found");
    if (task.state !== "succeeded") {
      return problem(409, "lookup_not_usable", { reason: "not_finished" });
    }
    const found = task.items?.find((i) => i.external_id === body.external_id);
    if (!found) return problem(409, "lookup_not_usable", { reason: "item_not_in_lookup" });
    const target = this.checkDestination(body.destination);
    if (target instanceof Response) return target;
    const destination = target.root;
    const check = this.checkFor(task, found);
    const rightsBasis = typeof body.rights_basis === "string" ? body.rights_basis : null;
    if (!check.permitted) {
      if (!(check.reason === "rights_basis_required" && rightsBasis)) {
        return problem(422, "download_not_permitted", { reason: check.reason });
      }
    }
    const exists = this.downloads.some(
      (d) =>
        d.externalId === found.external_id &&
        d.destination === destination &&
        !["succeeded", "failed", "cancelled"].includes(d.state),
    );
    if (exists) return problem(409, "download_exists");
    const download: FakeDownload = {
      id: id("9"),
      providerId: task.providerId,
      externalId: found.external_id,
      title: found.title,
      state: "queued",
      priority: (body.priority as FakeDownload["priority"] | undefined) ?? "normal",
      destination,
      libraryId: target.libraryId,
      relativePath: null,
      bytesDone: 0,
      bytesTotal: found.size_bytes,
      failure: null,
      rightsBasis,
      rightsRecordedBy: rightsBasis ? actor.username : null,
      createdBy: actor.username,
      subscriptionId: null,
      createdAt: NOW,
    };
    this.downloads.push(download);
    return json(this.downloadOut(download), 201);
  }

  private downloadRequest(downloadId: string, action: string | undefined): Response {
    const download = this.downloads.find((d) => d.id === downloadId);
    if (!download) return problem(404, "download_not_found");
    const allowed: Record<string, DownloadState[]> = {
      pause: ["queued", "running", "retry_scheduled"],
      resume: ["paused"],
      cancel: ["queued", "running", "paused", "retry_scheduled"],
      retry: ["failed", "cancelled", "retry_scheduled"],
    };
    if (action) {
      if (!allowed[action]?.includes(download.state)) {
        return problem(409, "invalid_download_state");
      }
      download.state = action === "pause" ? "paused" : action === "cancel" ? "cancelled" : "queued";
      if (action === "cancel") download.bytesDone = 0;
      if (action === "retry") download.failure = null;
    }
    return json(this.downloadOut(download));
  }

  private downloadOut(download: FakeDownload) {
    return {
      id: download.id,
      provider_id: download.providerId,
      external_id: download.externalId,
      title: download.title,
      state: download.state,
      priority: download.priority,
      destination: download.destination,
      library_id: download.libraryId,
      relative_path: download.relativePath,
      bytes_done: download.bytesDone,
      bytes_total: download.bytesTotal,
      expected_bytes: download.bytesTotal,
      attempts: download.state === "queued" ? 0 : 1,
      failures: download.failure ? 1 : 0,
      failure: download.failure,
      rights_basis: download.rightsBasis,
      rights_recorded_by: download.rightsRecordedBy,
      rights_recorded_at: download.rightsBasis ? NOW : null,
      options: {},
      created_at: download.createdAt,
      created_by: download.createdBy,
      subscription_id: download.subscriptionId,
      started_at: download.state === "queued" ? null : NOW,
      next_attempt_at: download.state === "retry_scheduled" ? NOW : null,
      finished_at: ["succeeded", "failed", "cancelled"].includes(download.state) ? NOW : null,
    };
  }

  private subscriptionOut(subscription: FakeSubscription) {
    const counts: Record<string, number> = {};
    for (const entry of subscription.items) counts[entry.state] = (counts[entry.state] ?? 0) + 1;
    return {
      id: subscription.id,
      provider_id: subscription.providerId,
      kind: subscription.kind,
      url: subscription.url,
      query: subscription.query,
      name: subscription.name,
      title: subscription.title,
      import_mode: subscription.importMode,
      since: subscription.since,
      item_order: subscription.itemOrder,
      interval_minutes: subscription.intervalMinutes,
      max_entries: subscription.maxEntries,
      destination: subscription.destination,
      priority: subscription.priority,
      options: {},
      filename_template: subscription.filenameTemplate,
      rights_basis: subscription.rightsBasis,
      rights_recorded_by: subscription.rightsRecordedBy,
      rights_recorded_at: subscription.rightsBasis ? NOW : null,
      enabled: subscription.enabled,
      paused_reason: subscription.pausedReason,
      owner: subscription.owner,
      created_at: NOW,
      updated_at: NOW,
      checks: subscription.checks,
      last_checked_at: subscription.lastCheckedAt,
      next_check_at: NOW,
      last_error: subscription.lastError,
      checking: subscription.checking,
      items: counts,
    };
  }

  private createSubscription(actor: MediaActor, body: Record<string, unknown>): Response {
    const provider = this.providers.find((p) => p.id === body.provider_id);
    if (!provider) return problem(404, "unknown_provider");
    if (!provider.enabled) {
      return problem(409, "provider_disabled", { provider_id: provider.id });
    }
    const kind = body.kind as FakeSubscription["kind"];
    const needed =
      kind === "search" ? "search" : kind === "channel" ? "list_channel" : "list_playlist";
    if (!provider.capabilities.includes(needed)) return problem(409, "capability_not_supported");
    if (kind !== "search") {
      const url = typeof body.url === "string" ? body.url : "";
      if (!/^https:\/\/(www\.)?youtube\.com\//.test(url))
        return problem(422, "no_provider_for_url");
      if (kind === "playlist" && !url.includes("list=")) {
        return problem(422, "wrong_kind_of_url");
      }
    }
    const name = typeof body.name === "string" ? body.name.trim() : "";
    if (!name)
      return problem(422, "validation_error", { errors: [{ field: "name", message: "" }] });
    const target = this.checkDestination(body.destination);
    if (target instanceof Response) return target;
    // Core keeps null for the downloads folder (the subscription follows it if it moves).
    const destination = typeof body.destination === "string" ? target.root : null;
    const rightsBasis = typeof body.rights_basis === "string" ? body.rights_basis : null;
    const subscription = this.addSubscription({
      providerId: provider.id,
      kind,
      url: typeof body.url === "string" ? body.url : null,
      query: (body.query as Record<string, unknown> | null | undefined) ?? null,
      name,
      importMode: body.import_mode as FakeSubscription["importMode"],
      since: typeof body.since === "string" ? body.since : null,
      intervalMinutes: typeof body.interval_minutes === "number" ? body.interval_minutes : 360,
      destination,
      rightsBasis,
      rightsRecordedBy: rightsBasis ? actor.username : null,
      owner: actor.username,
      checking: true,
    });
    return json(this.subscriptionOut(subscription), 201);
  }

  private subscriptionRequest(
    actor: MediaActor,
    match: RegExpExecArray,
    url: URL,
    body: Record<string, unknown>,
  ): Response {
    const [, method, subscriptionId, part, itemId, itemAction] = match;
    const subscription = this.subscriptions.find((s) => s.id === subscriptionId);
    if (!subscription) return problem(404, "subscription_not_found");
    if (part === "items" && itemId && method === "POST") {
      const entry = subscription.items.find((i) => i.id === itemId);
      if (!entry) return problem(404, "subscription_item_not_found");
      if (itemAction === "skip") {
        if (!entry.downloadId) {
          entry.state = "skipped";
          entry.skipReason = "by_hand";
        }
      } else if (!entry.downloadId) {
        entry.state = "queued";
        const download: FakeDownload = {
          id: id("9"),
          providerId: subscription.providerId,
          externalId: entry.externalId,
          title: entry.title ?? entry.externalId,
          state: "queued",
          priority: subscription.priority,
          destination: subscription.destination ?? this.downloadsFolder,
          libraryId: null,
          relativePath: null,
          bytesDone: 0,
          bytesTotal: null,
          failure: null,
          rightsBasis: subscription.rightsBasis,
          rightsRecordedBy: subscription.rightsRecordedBy,
          createdBy: actor.username,
          subscriptionId: subscription.id,
          createdAt: NOW,
        };
        this.downloads.push(download);
        entry.downloadId = download.id;
      }
      return json(subscriptionItemOut(entry));
    }
    if (part === "items" && method === "GET") {
      const states = url.searchParams.getAll("state");
      return json({
        items: subscription.items
          .filter((i) => states.length === 0 || states.includes(i.state))
          .map(subscriptionItemOut),
        next_cursor: null,
      });
    }
    if (part === "check" && method === "POST") {
      subscription.checking = true;
      return json(this.subscriptionOut(subscription), 202);
    }
    if (!part && method === "GET") return json(this.subscriptionOut(subscription));
    if (!part && method === "DELETE") {
      this.subscriptions = this.subscriptions.filter((s) => s !== subscription);
      for (const download of this.downloads) {
        if (download.subscriptionId === subscription.id) download.subscriptionId = null;
      }
      return new Response(null, { status: 204 });
    }
    if (!part && method === "PATCH") {
      if (typeof body.name === "string") subscription.name = body.name.trim();
      if (typeof body.enabled === "boolean") {
        subscription.enabled = body.enabled;
        if (body.enabled) subscription.pausedReason = null;
      }
      if (typeof body.interval_minutes === "number") {
        subscription.intervalMinutes = body.interval_minutes;
      }
      if (typeof body.import_mode === "string") {
        subscription.importMode = body.import_mode as FakeSubscription["importMode"];
      }
      if ("since" in body) subscription.since = typeof body.since === "string" ? body.since : null;
      if ("destination" in body) {
        const target = this.checkDestination(body.destination);
        if (target instanceof Response) return target;
        subscription.destination = typeof body.destination === "string" ? target.root : null;
      }
      if ("rights_basis" in body) {
        subscription.rightsBasis = typeof body.rights_basis === "string" ? body.rights_basis : null;
        subscription.rightsRecordedBy = subscription.rightsBasis ? actor.username : null;
      }
      return json(this.subscriptionOut(subscription));
    }
    return problem(405, "method_not_allowed");
  }
}

function subscriptionItemOut(entry: FakeSubscriptionItem) {
  return {
    id: entry.id,
    external_id: entry.externalId,
    title: entry.title,
    published_at: entry.publishedAt,
    position: entry.position,
    listed: true,
    first_seen_at: NOW,
    last_seen_at: NOW,
    state: entry.state,
    skip_reason: entry.skipReason,
    detail: null,
    picked: entry.state === "queued" ? true : null,
    download_id: entry.downloadId,
  };
}

/** A subscription item for tests. */
export function subscriptionItem(
  title: string,
  init: Partial<FakeSubscriptionItem> = {},
): FakeSubscriptionItem {
  return {
    id: id("a"),
    externalId: `yt:${title.toLowerCase().replace(/\W+/g, "-")}`,
    title,
    publishedAt: NOW,
    position: null,
    state: "wanted",
    skipReason: null,
    downloadId: null,
    ...init,
  };
}

function item(externalId: string, title: string, extra: Partial<FakeItem> = {}): FakeItem {
  return {
    external_id: externalId,
    kind: "video",
    title,
    description: null,
    duration_seconds: null,
    size_bytes: null,
    published_at: NOW,
    available_from: null,
    available_until: null,
    availability: "available",
    drm_protected: false,
    license: null,
    channel: null,
    series: null,
    private_copy_eligible: false,
    ...extra,
  };
}

function parentOf(path: string): string {
  return path.slice(0, path.lastIndexOf("/")) || "/";
}

function overlaps(first: string, second: string): boolean {
  return first === second || first.startsWith(`${second}/`) || second.startsWith(`${first}/`);
}

function byName(a: FakeLibrary, b: FakeLibrary): number {
  return a.name.localeCompare(b.name);
}
