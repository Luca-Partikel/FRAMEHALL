import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApi } from "./api-context";
import { call } from "./client";
import type { components } from "./schema";

export type Library = components["schemas"]["LibraryOut"];
export type LibraryKind = components["schemas"]["LibraryKind"];
export type NewLibrary = components["schemas"]["LibraryCreate"];
export type LibraryChanges = components["schemas"]["LibraryUpdate"];
export type FolderPage = components["schemas"]["FolderPageOut"];
export type RootProblem = components["schemas"]["RootProblem"];

export const LIBRARY_KINDS: readonly LibraryKind[] = ["movies", "shows", "music", "videos"];
/** Core's limits (core/src/framehall/library). */
export const LIBRARY_NAME_MAX = 100;
export const LIBRARY_ROOTS_MAX = 32;
/** Metadata languages offered in Studio; Core accepts any BCP 47 code. */
export const LIBRARY_LANGUAGES = ["de", "en", "fr", "es", "it", "nl", "pl", "tr", "ja"] as const;

/** How often Studio looks again while a scan is waiting or running. */
const SCAN_POLL_MS = 2000;

export const libraryKeys = {
  all: ["libraries"] as const,
  one: (libraryId: string) => ["libraries", libraryId] as const,
  folders: (path: string | null, cursor: string | null) =>
    ["libraries", "folders", path, cursor] as const,
};

export function isScanning(library: Library): boolean {
  return library.scan.state === "queued" || library.scan.state === "running";
}

/** Every library, sorted by name. Refreshes itself while a scan waits or runs. */
export function useLibraries() {
  const api = useApi();
  return useQuery({
    queryKey: libraryKeys.all,
    queryFn: ({ signal }) => call(() => api.GET("/api/v1/libraries", { signal })),
    refetchInterval: (query) => (query.state.data?.some(isScanning) ? SCAN_POLL_MS : false),
  });
}

export function useLibrary(libraryId: string) {
  const api = useApi();
  return useQuery({
    queryKey: libraryKeys.one(libraryId),
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/libraries/{library_id}", {
          params: { path: { library_id: libraryId } },
          signal,
        }),
      ),
    refetchInterval: (query) =>
      query.state.data && isScanning(query.state.data) ? SCAN_POLL_MS : false,
  });
}

/** One page of the server's folders below `path`; the media folders without it. */
export function useFolders(path: string | null, cursor: string | null = null) {
  const api = useApi();
  return useQuery({
    queryKey: libraryKeys.folders(path, cursor),
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/libraries/folders", {
          params: { query: { path: path ?? undefined, cursor: cursor ?? undefined } },
          signal,
        }),
      ),
    // Folders change on disk without Core knowing: always ask again.
    staleTime: 0,
  });
}

export function useCreateLibrary() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (library: NewLibrary) =>
      call(() => api.POST("/api/v1/libraries", { body: library })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: libraryKeys.all, exact: true }),
  });
}

export function useUpdateLibrary(libraryId: string) {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (changes: LibraryChanges) =>
      call(() =>
        api.PATCH("/api/v1/libraries/{library_id}", {
          params: { path: { library_id: libraryId } },
          body: changes,
        }),
      ),
    onSuccess: async (library) => {
      queryClient.setQueryData(libraryKeys.one(libraryId), library);
      await queryClient.invalidateQueries({ queryKey: libraryKeys.all, exact: true });
    },
  });
}

export function useDeleteLibrary() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (libraryId: string) =>
      call(() =>
        api.DELETE("/api/v1/libraries/{library_id}", {
          params: { path: { library_id: libraryId } },
        }),
      ),
    // Only the list: the deleted library's page is still open until Studio leaves it.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: libraryKeys.all, exact: true }),
  });
}

export function useScanLibrary() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ libraryId, full }: { libraryId: string; full: boolean }) =>
      call(() =>
        api.POST("/api/v1/libraries/{library_id}/scan", {
          params: { path: { library_id: libraryId }, query: { full } },
        }),
      ),
    onSuccess: (_accepted, { libraryId }) =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: libraryKeys.all, exact: true }),
        queryClient.invalidateQueries({ queryKey: libraryKeys.one(libraryId) }),
      ]),
  });
}

export function useRefreshLibraryMetadata() {
  const api = useApi();
  return useMutation({
    mutationFn: (libraryId: string) =>
      call(() =>
        api.POST("/api/v1/libraries/{library_id}/metadata/refresh", {
          params: { path: { library_id: libraryId } },
        }),
      ),
  });
}

/**
 * Removes the entries of folders that the last scan found empty: Core marks them and scans;
 * a marked folder that has files again, or cannot be reached, keeps everything. Needs a
 * recent password (`reauthentication_required`).
 */
export function useRemoveEmptyRoots() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ libraryId, roots }: { libraryId: string; roots: string[] }) =>
      call(() =>
        api.POST("/api/v1/libraries/{library_id}/remove-empty-roots", {
          params: { path: { library_id: libraryId } },
          body: { roots },
        }),
      ),
    onSuccess: (_accepted, { libraryId }) =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: libraryKeys.all, exact: true }),
        queryClient.invalidateQueries({ queryKey: libraryKeys.one(libraryId) }),
      ]),
  });
}
