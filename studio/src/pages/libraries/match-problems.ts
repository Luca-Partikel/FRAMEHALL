import { ApiProblem, type ProblemMessage } from "../../api/problem";
import { i18n } from "../../i18n";
import { libraryProblem } from "./problems";

/** Matching codes with a sentence of their own (docs/API.md, "Metadata and artwork"). */
const MATCH_CODES = [
  "metadata_providers_disabled",
  "metadata_match_in_progress",
  "metadata_provider_unsupported",
  "item_not_found",
  "item_not_matchable",
  "query_blank",
  "metadata_provider_unavailable",
] as const;

type MatchCode = (typeof MATCH_CODES)[number];

function isMatchCode(code: string): code is MatchCode {
  return (MATCH_CODES as readonly string[]).includes(code);
}

/** What to tell people when looking at or changing a match fails. */
export function matchProblem(error: unknown): ProblemMessage {
  if (error instanceof ApiProblem && isMatchCode(error.code)) {
    return {
      title: i18n.t(`libraries.match.errors.${error.code}`),
      description: "",
      code: error.code,
    };
  }
  return libraryProblem(error);
}

/** A metadata provider's name as its terms ask for it; the id for one Studio doesn't know. */
export function providerName(provider: string): string {
  if (provider === "tmdb") return "TMDB";
  if (provider === "tvmaze") return "TVmaze";
  return provider;
}
