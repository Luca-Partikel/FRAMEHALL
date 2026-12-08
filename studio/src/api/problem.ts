import { currentLanguage, i18n } from "../i18n";

/**
 * Errors from Core are RFC 9457 problem documents with a stable `code` (docs/API.md).
 * Studio branches on `code`, never on `title` or `detail`.
 */

export interface FieldProblem {
  field: string;
  message: string;
}

const REQUEST_ID_HEADER = "X-Request-ID";

/** Core answered with an error status. */
export class ApiProblem extends Error {
  override readonly name = "ApiProblem";
  readonly status: number;
  readonly code: string;
  readonly title: string;
  readonly detail: string | undefined;
  readonly errors: readonly FieldProblem[];
  /** Correlates the failure with Core's log. */
  readonly requestId: string | undefined;
  /** Seconds to wait before retrying, from `Retry-After` (429, 503). */
  readonly retryAfterSeconds: number | undefined;
  /** Why, for codes that carry a reason (`download_not_permitted`, `url_rejected`, ...). */
  readonly reason: string | undefined;
  /** Invalid provider settings (`invalid_provider_config`). */
  readonly configErrors: readonly FieldProblem[];
  /** The provider an answer is about (`provider_disabled`). */
  readonly providerId: string | undefined;

  constructor(init: {
    status: number;
    code: string;
    title: string;
    detail?: string | undefined;
    errors?: readonly FieldProblem[];
    requestId?: string | undefined;
    retryAfterSeconds?: number | undefined;
    reason?: string | undefined;
    configErrors?: readonly FieldProblem[];
    providerId?: string | undefined;
  }) {
    super(`${init.status} ${init.code}: ${init.title}`);
    this.status = init.status;
    this.code = init.code;
    this.title = init.title;
    this.detail = init.detail;
    this.errors = init.errors ?? [];
    this.requestId = init.requestId;
    this.retryAfterSeconds = init.retryAfterSeconds;
    this.reason = init.reason;
    this.configErrors = init.configErrors ?? [];
    this.providerId = init.providerId;
  }
}

/** Core could not be reached at all (offline, DNS, refused connection, proxy error page). */
export class NetworkError extends Error {
  override readonly name = "NetworkError";

  constructor(cause?: unknown) {
    super("FRAMEHALL Core could not be reached", { cause });
  }
}

/** Fallback codes for responses without a problem document; they match Core's own codes. */
const statusCodes: Record<number, string> = {
  400: "bad_request",
  401: "unauthorized",
  403: "forbidden",
  404: "not_found",
  405: "method_not_allowed",
  409: "conflict",
  413: "payload_too_large",
  415: "unsupported_media_type",
  422: "validation_error",
  429: "rate_limited",
  500: "internal_error",
  502: "bad_gateway",
  503: "service_unavailable",
  504: "gateway_timeout",
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function fieldProblems(value: unknown): FieldProblem[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) =>
    isRecord(item) && typeof item.field === "string" && typeof item.message === "string"
      ? [{ field: item.field, message: item.message }]
      : [],
  );
}

function retryAfter(headers: Headers): number | undefined {
  const value = headers.get("Retry-After");
  if (value === null) return undefined;
  const seconds = Number(value);
  if (Number.isFinite(seconds) && seconds >= 0) return seconds;
  const date = Date.parse(value);
  return Number.isNaN(date) ? undefined : Math.max(0, Math.ceil((date - Date.now()) / 1000));
}

/**
 * Builds an ApiProblem from an error response and its parsed body. Bodies that are not
 * problem documents (proxies, HTML error pages) get a code derived from the status.
 */
export function problemFromResponse(response: Response, body: unknown): ApiProblem {
  const problem = isRecord(body) ? body : {};
  const status = typeof problem.status === "number" ? problem.status : response.status;
  return new ApiProblem({
    status,
    code:
      typeof problem.code === "string" ? problem.code : (statusCodes[status] ?? `http_${status}`),
    title:
      typeof problem.title === "string" ? problem.title : response.statusText || `HTTP ${status}`,
    detail: typeof problem.detail === "string" ? problem.detail : undefined,
    errors: fieldProblems(problem.errors),
    requestId: response.headers.get(REQUEST_ID_HEADER) ?? undefined,
    retryAfterSeconds: retryAfter(response.headers),
    reason: typeof problem.reason === "string" ? problem.reason : undefined,
    configErrors: fieldProblems(problem.config_errors),
    providerId: typeof problem.provider_id === "string" ? problem.provider_id : undefined,
  });
}

/** Reads a problem document from a response without consuming the original body. */
export async function peekProblem(response: Response): Promise<ApiProblem> {
  let body: unknown;
  try {
    body = await response.clone().json();
  } catch {
    body = undefined;
  }
  return problemFromResponse(response, body);
}

export interface ProblemMessage {
  title: string;
  description: string;
  /** Shown to users for support; undefined for network failures. */
  code: string | undefined;
}

/**
 * Text that Core wrote (a problem `detail`, a field message). Core writes English, so other
 * languages get Studio's own `fallback` instead.
 */
export function coreText(text: string | undefined, fallback: string): string {
  return text && currentLanguage() === "en" ? text : fallback;
}

/** A human explanation of any error thrown by the API layer, for ErrorState and toasts. */
export function describeError(error: unknown): ProblemMessage {
  const t = i18n.t;
  if (error instanceof NetworkError) {
    return {
      title: t("errors.network.title"),
      description: t("errors.network.description"),
      code: undefined,
    };
  }
  if (error instanceof ApiProblem) {
    const known = knownProblems[error.code];
    if (known) {
      return {
        title: t(`errors.${known}.title`),
        description: t(`errors.${known}.description`),
        code: error.code,
      };
    }
    return { title: titleFor(error), description: descriptionFor(error), code: error.code };
  }
  return {
    title: t("errors.unexpected.title"),
    description: t("errors.unexpected.description"),
    code: undefined,
  };
}

/** Codes whose meaning does not depend on the request that failed, by catalog entry. */
const knownProblems: Partial<Record<string, "httpsRequired" | "csrfFailed">> = {
  https_required: "httpsRequired",
  csrf_failed: "csrfFailed",
};

function titleFor(problem: ApiProblem): string {
  const t = i18n.t;
  if (problem.status === 401) return t("errors.unauthorized.title");
  if (problem.status === 403) return t("errors.forbidden.title");
  if (problem.status === 404) return t("errors.notFound.title");
  if (problem.status === 429) return t("errors.rateLimited.title");
  if (problem.status >= 500) return t("errors.server.title");
  return coreText(problem.title, t("errors.rejected.title"));
}

function descriptionFor(problem: ApiProblem): string {
  const t = i18n.t;
  if (problem.status === 429) {
    return problem.retryAfterSeconds === undefined
      ? t("errors.rateLimited.wait")
      : t("errors.rateLimited.retryIn", { time: formatSeconds(problem.retryAfterSeconds) });
  }
  if (problem.status === 401) return t("errors.unauthorized.description");
  if (problem.status === 403) return t("errors.forbidden.description");
  if (problem.status >= 500) {
    return coreText(problem.detail, t("errors.server.description"));
  }
  if (problem.status === 404) return coreText(problem.detail, t("errors.notFound.description"));
  return coreText(problem.detail ?? problem.title, t("errors.rejected.description"));
}

function formatSeconds(seconds: number): string {
  if (seconds < 90) return i18n.t("errors.seconds", { count: seconds });
  return i18n.t("errors.minutes", { count: Math.ceil(seconds / 60) });
}
