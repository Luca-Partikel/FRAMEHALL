import { describeError, ApiProblem, type ProblemMessage } from "../../api/problem";
import { i18n } from "../../i18n";

/** Library codes with a sentence of their own (docs/API.md, libraries). */
const KNOWN = [
  "library_not_found",
  "library_name_taken",
  "library_root_in_use",
  "invalid_library_root",
  "item_not_matchable",
  "not_a_library_root",
] as const;

type KnownCode = (typeof KNOWN)[number];

function isKnown(code: string): code is KnownCode {
  return (KNOWN as readonly string[]).includes(code);
}

/** What to tell people when a library change fails. */
export function libraryProblem(error: unknown): ProblemMessage {
  if (error instanceof ApiProblem && isKnown(error.code)) {
    return { title: i18n.t(`libraries.errors.${error.code}`), description: "", code: error.code };
  }
  return describeError(error);
}
