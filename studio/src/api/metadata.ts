import { useMutation, useQuery } from "@tanstack/react-query";

import { useApi } from "./api-context";
import { call } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type MetadataState = Schemas["MetadataState"];
export type MatchCandidates = Schemas["MatchCandidatesOut"];
export type MatchCandidate = Schemas["MatchCandidateOut"];
export type MatchRequest = Schemas["MatchRequest"];
export type Job = Schemas["JobDetailOut"];
export type TitleToCheck = Schemas["ItemSummary"];

/** How many titles to check Studio lists at once. */
export const TITLES_TO_CHECK_MAX = 100;

/** How often Studio asks again while a match job runs. */
const JOB_POLL_MS = 2000;

export const metadataKeys = {
  /** Everything about items: lists, details and candidates. */
  items: ["items"] as const,
  toCheck: (libraryId: string) => ["items", "to-check", libraryId] as const,
  candidates: (itemId: string) => ["items", itemId, "match-candidates"] as const,
  search: (itemId: string, q: string, year: number | null) =>
    ["items", itemId, "match-search", q, year] as const,
  job: (jobId: string) => ["jobs", jobId] as const,
};

export function isJobDone(job: Job): boolean {
  return job.state === "succeeded" || job.state === "failed" || job.state === "cancelled";
}

/** A library's movies and shows that FRAMEHALL could not match for sure. */
export function useTitlesToCheck(libraryId: string) {
  const api = useApi();
  return useQuery({
    queryKey: metadataKeys.toCheck(libraryId),
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/items", {
          params: {
            query: {
              library_id: libraryId,
              kind: ["movie", "show"],
              metadata_state: ["needs_confirmation", "unmatched"],
              limit: TITLES_TO_CHECK_MAX,
            },
          },
          signal,
        }),
      ),
    staleTime: 0,
  });
}

/** What the last search found for a movie or show, and where it is matched now. */
export function useMatchCandidates(itemId: string) {
  const api = useApi();
  return useQuery({
    queryKey: metadataKeys.candidates(itemId),
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/items/{item_id}/match-candidates", {
          params: { path: { item_id: itemId } },
          signal,
        }),
      ),
    staleTime: 0,
  });
}

export interface MatchSearchTerms {
  q: string;
  year: number | null;
}

/** Searches the metadata providers for a movie or show, live (only `q` and `year` go out). */
export function useMatchSearch(itemId: string, terms: MatchSearchTerms | null) {
  const api = useApi();
  return useQuery({
    queryKey: metadataKeys.search(itemId, terms?.q ?? "", terms?.year ?? null),
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/items/{item_id}/match-search", {
          params: {
            path: { item_id: itemId },
            query: { q: terms?.q ?? "", ...(terms?.year && { year: terms.year }) },
          },
          signal,
        }),
      ),
    enabled: terms !== null,
    staleTime: Infinity,
    // Providers limit how often Core may ask: never retry on its own.
    retry: false,
  });
}

/** Matches a movie or show to a provider entry; Core answers with the job that applies it. */
export function useMatchItem() {
  const api = useApi();
  return useMutation({
    mutationFn: ({ itemId, match }: { itemId: string; match: MatchRequest }) =>
      call(() =>
        api.POST("/api/v1/items/{item_id}/match", {
          params: { path: { item_id: itemId } },
          body: match,
        }),
      ),
  });
}

/** A background job, followed until it ends. */
export function useJob(jobId: string | null) {
  const api = useApi();
  return useQuery({
    queryKey: metadataKeys.job(jobId ?? ""),
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/jobs/{job_id}", { params: { path: { job_id: jobId ?? "" } }, signal }),
      ),
    enabled: jobId !== null,
    refetchInterval: (query) =>
      query.state.data && isJobDone(query.state.data) ? false : JOB_POLL_MS,
    staleTime: Infinity,
  });
}
