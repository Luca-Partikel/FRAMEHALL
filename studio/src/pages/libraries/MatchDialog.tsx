import { type SyntheticEvent, useState } from "react";
import { Form } from "react-aria-components";
import { useTranslation } from "react-i18next";

import {
  type MatchCandidate,
  type MatchRequest,
  type MatchSearchTerms,
  useMatchCandidates,
  useMatchItem,
  useMatchSearch,
} from "../../api/metadata";
import { Button } from "../../design-system/Button";
import { Dialog } from "../../design-system/Dialog";
import { FormAlert } from "../../design-system/FormAlert";
import { Radio, RadioGroup } from "../../design-system/RadioGroup";
import { LoadingRegion, Skeleton } from "../../design-system/Skeleton";
import { TextField } from "../../design-system/TextField";
import { matchProblem, providerName } from "./match-problems";
import { parseMatchLink } from "./match-links";

/** The title to match: a movie or a show. */
export interface MatchSubject {
  id: string;
  title: string;
  year: number | null;
  kind: "movie" | "show";
}

export interface MatchDialogProps {
  item: MatchSubject;
  onClose: () => void;
  /** Core accepted the match: `jobId` applies it. */
  onStarted: (jobId: string) => void;
}

const OTHER = "other";
/** Core's limits for a manual search (GET /items/{id}/match-search). */
const QUERY_MAX = 200;
const YEAR = /^[0-9]{4}$/;

function candidateKey(candidate: MatchCandidate): string {
  return `${candidate.provider}:${candidate.provider_id}`;
}

/** Confirms the entry FRAMEHALL found for a title, or picks another one. */
export function MatchDialog({ item, onClose, onStarted }: MatchDialogProps) {
  const { t } = useTranslation();
  const found = useMatchCandidates(item.id);
  const match = useMatchItem();
  const [terms, setTerms] = useState<MatchSearchTerms | null>(null);
  const search = useMatchSearch(item.id, terms);
  // A search's results take the place of what the last automatic search found.
  const candidates = (terms ? search.data?.candidates : found.data?.candidates) ?? [];
  const [choice, setChoice] = useState<string | null>(null);
  const chosen = choice ?? (candidates[0] ? candidateKey(candidates[0]) : OTHER);
  const [link, setLink] = useState("");
  const [linkError, setLinkError] = useState<string>();

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setLinkError(undefined);
    let request: MatchRequest;
    if (chosen === OTHER) {
      const target = parseMatchLink(link, item.kind);
      if (target === "unreadable" || target === "wrongKind") {
        setLinkError(
          target === "unreadable"
            ? t("libraries.match.linkUnreadable")
            : t(`libraries.match.linkWrongKind.${item.kind}`),
        );
        return;
      }
      request = { provider: target.provider, provider_id: target.providerId };
    } else {
      const candidate = candidates.find((entry) => candidateKey(entry) === chosen);
      if (!candidate) return;
      request = {
        provider: candidate.provider as MatchRequest["provider"],
        provider_id: candidate.provider_id,
      };
    }
    match.mutate(
      { itemId: item.id, match: request },
      {
        onSuccess: (accepted) => {
          onStarted(accepted.job_id);
          onClose();
        },
      },
    );
  };

  const failure = match.error ? matchProblem(match.error) : undefined;
  const searchFailure = terms && search.error ? matchProblem(search.error) : undefined;
  const loadFailure = !found.data && found.error ? matchProblem(found.error) : undefined;
  const state = found.data?.metadata_state;
  const current =
    found.data?.provider && found.data.provider_id
      ? { provider: providerName(found.data.provider), id: found.data.provider_id }
      : undefined;

  return (
    <Dialog
      title={t("libraries.match.title", { title: item.title })}
      description={item.year === null ? undefined : String(item.year)}
      size="lg"
      isOpen
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      {loadFailure ? (
        <FormAlert title={loadFailure.title}>{loadFailure.description}</FormAlert>
      ) : !found.data ? (
        <LoadingRegion label={t("libraries.match.loading")} className="flex flex-col gap-3">
          <Skeleton className="h-5 w-3/4" />
          <Skeleton className="h-24 w-full" />
        </LoadingRegion>
      ) : (
        <div className="flex flex-col gap-8">
          <p className="text-body text-fg">
            {state === "matched" && current
              ? t("libraries.match.state.matched", current)
              : state === "manual"
                ? t("libraries.match.state.manual")
                : state === "needs_confirmation"
                  ? t("libraries.match.state.needs_confirmation")
                  : t("libraries.match.state.unmatched")}
          </p>
          <MatchSearch
            initialQuery={item.title}
            isPending={search.isFetching}
            failure={searchFailure}
            onSearch={(next) => {
              setTerms(next);
              setChoice(null);
            }}
          />
          {terms && search.data?.candidates.length === 0 && (
            <p className="text-body-sm text-fg-muted">{t("libraries.match.search.none")}</p>
          )}
          <Form
            onSubmit={submit}
            validationErrors={linkError ? { link: linkError } : {}}
            className="flex flex-col gap-6"
          >
            {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
            <RadioGroup
              label={t("libraries.match.entries")}
              value={chosen}
              onChange={(value) => {
                setChoice(value);
                setLinkError(undefined);
              }}
              isRequired
            >
              {candidates.map((candidate) => (
                <Radio
                  key={candidateKey(candidate)}
                  value={candidateKey(candidate)}
                  description={<CandidateFacts candidate={candidate} />}
                >
                  {candidate.year === null
                    ? candidate.title
                    : t("libraries.match.titleYear", {
                        title: candidate.title,
                        year: candidate.year,
                      })}
                </Radio>
              ))}
              <Radio value={OTHER} description={t("libraries.match.otherHelp")}>
                {t("libraries.match.other")}
              </Radio>
            </RadioGroup>
            {chosen === OTHER && (
              <TextField
                label={t("libraries.match.link")}
                description={t(`libraries.match.linkHelp.${item.kind}`)}
                name="link"
                value={link}
                onChange={(value) => {
                  setLink(value);
                  setLinkError(undefined);
                }}
                isRequired
                maxLength={2048}
                autoComplete="off"
                verbatim
                errorMessage={(validation) =>
                  validation.validationDetails.valueMissing
                    ? t("fields.required")
                    : (validation.validationErrors[0] ?? "")
                }
              />
            )}
            <div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
              <Button variant="secondary" onPress={onClose} isDisabled={match.isPending}>
                {t("common.cancel")}
              </Button>
              <Button
                type="submit"
                variant="primary"
                isPending={match.isPending}
                pendingLabel={t("libraries.match.using")}
              >
                {t("libraries.match.use")}
              </Button>
            </div>
          </Form>
        </div>
      )}
    </Dialog>
  );
}

function CandidateFacts({ candidate }: { candidate: MatchCandidate }) {
  const { t } = useTranslation();
  const facts = [
    providerName(candidate.provider),
    t("libraries.match.score", { score: Math.round(candidate.score * 100) }),
  ];
  return (
    <span className="flex flex-col gap-1">
      <span>{facts.join(" · ")}</span>
      {candidate.original_title && candidate.original_title !== candidate.title && (
        <span>{t("libraries.match.originalTitle", { title: candidate.original_title })}</span>
      )}
      {candidate.overview && <span className="line-clamp-3">{candidate.overview}</span>}
    </span>
  );
}

/** Searches the providers by title and year, when the entries found are all wrong. */
function MatchSearch({
  initialQuery,
  isPending,
  failure,
  onSearch,
}: {
  initialQuery: string;
  isPending: boolean;
  failure: { title: string; description: string } | undefined;
  onSearch: (terms: MatchSearchTerms) => void;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState(initialQuery);
  const [year, setYear] = useState("");
  const [yearError, setYearError] = useState<string>();

  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    const wanted = year.trim();
    const number = Number(wanted);
    if (wanted && (!YEAR.test(wanted) || number < 1800 || number > 2200)) {
      setYearError(t("libraries.match.search.yearInvalid"));
      return;
    }
    setYearError(undefined);
    onSearch({ q: query.trim(), year: wanted ? number : null });
  };

  return (
    <section aria-labelledby="match-search" className="flex flex-col gap-4">
      <h3 id="match-search" className="text-body font-semibold text-fg">
        {t("libraries.match.search.title")}
      </h3>
      <Form
        onSubmit={submit}
        validationErrors={yearError ? { year: yearError } : {}}
        className="flex flex-col gap-4"
      >
        {failure && <FormAlert title={failure.title}>{failure.description}</FormAlert>}
        <div className="grid gap-4 sm:grid-cols-[1fr_8rem]">
          <TextField
            label={t("libraries.match.search.query")}
            name="q"
            value={query}
            onChange={setQuery}
            isRequired
            maxLength={QUERY_MAX}
            autoComplete="off"
            errorMessage={t("fields.required")}
          />
          <TextField
            label={t("libraries.match.search.year")}
            name="year"
            value={year}
            onChange={(value) => {
              setYear(value);
              setYearError(undefined);
            }}
            inputMode="numeric"
            maxLength={4}
            autoComplete="off"
            errorMessage={(validation) => validation.validationErrors[0] ?? ""}
          />
        </div>
        <p className="text-caption text-fg-muted">{t("libraries.match.search.help")}</p>
        <div>
          <Button
            type="submit"
            variant="secondary"
            isPending={isPending}
            pendingLabel={t("libraries.match.search.searching")}
          >
            {t("libraries.match.search.submit")}
          </Button>
        </div>
      </Form>
    </section>
  );
}
