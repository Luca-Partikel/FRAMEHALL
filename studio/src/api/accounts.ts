import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { useApi } from "./api-context";
import { authKeys } from "./auth";
import { call } from "./client";
import type { components } from "./schema";

export type User = components["schemas"]["UserOut"];
export type UserRole = components["schemas"]["UserRole"];
export type Session = components["schemas"]["SessionInfo"];
export type ProfileChanges = components["schemas"]["ProfileUpdate"];
export type NewProfile = components["schemas"]["ProfileCreate"];
export type NewUser = components["schemas"]["UserCreate"];
export type UserChanges = components["schemas"]["UserUpdate"];

/** Core's limits for profile pictures (docs/API.md, profile pictures). */
export const AVATAR_TYPES = ["image/jpeg", "image/png", "image/webp"] as const;
export const AVATAR_MAX_BYTES = 10 * 1024 * 1024;

export const accountKeys = {
  users: ["users"] as const,
  user: (userId: string) => ["users", userId] as const,
  userProfiles: (userId: string) => ["users", userId, "profiles"] as const,
  userSessions: (userId: string) => ["users", userId, "sessions"] as const,
  ownSessions: ["auth", "sessions"] as const,
};

/** The largest page Core serves; lists here are short, so every page is loaded. */
const PAGE = 200;

async function allPages<T>(
  load: (cursor: string | undefined) => Promise<{ items: T[]; next_cursor?: string | null }>,
): Promise<T[]> {
  const items: T[] = [];
  let cursor: string | undefined;
  do {
    const page = await load(cursor);
    items.push(...page.items);
    cursor = page.next_cursor ?? undefined;
  } while (cursor);
  return items;
}

// Accounts ------------------------------------------------------------------------------

/** Every account on the server (`users.read`). */
export function useUsers() {
  const api = useApi();
  return useQuery({
    queryKey: accountKeys.users,
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        call(() =>
          api.GET("/api/v1/users", { params: { query: { limit: PAGE, cursor } }, signal }),
        ),
      ),
  });
}

export function useUser(userId: string) {
  const api = useApi();
  return useQuery({
    queryKey: accountKeys.user(userId),
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/users/{user_id}", { params: { path: { user_id: userId } }, signal }),
      ),
  });
}

export function useCreateUser() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (user: NewUser) => call(() => api.POST("/api/v1/users", { body: user })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: accountKeys.users }),
  });
}

export function useUpdateUser(userId: string) {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (changes: UserChanges) =>
      call(() =>
        api.PATCH("/api/v1/users/{user_id}", {
          params: { path: { user_id: userId } },
          body: changes,
        }),
      ),
    onSuccess: async (user) => {
      queryClient.setQueryData(accountKeys.user(userId), user);
      // Disabling and new passwords sign devices out; a role change can restrict profiles.
      await queryClient.invalidateQueries({ queryKey: accountKeys.users });
    },
  });
}

export function useDeleteUser() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (userId: string) =>
      call(() => api.DELETE("/api/v1/users/{user_id}", { params: { path: { user_id: userId } } })),
    // Only the list: the deleted account's own page is still open until Studio leaves it.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: accountKeys.users, exact: true }),
  });
}

// Signed-in devices ---------------------------------------------------------------------

/**
 * Signed-in devices: of the signed-in account without `userId`, of another account
 * (`sessions.manage`) with it.
 */
export function useSessions(userId?: string) {
  const api = useApi();
  return useQuery({
    queryKey: userId ? accountKeys.userSessions(userId) : accountKeys.ownSessions,
    queryFn: ({ signal }) =>
      allPages((cursor) =>
        userId
          ? call(() =>
              api.GET("/api/v1/users/{user_id}/sessions", {
                params: { path: { user_id: userId }, query: { limit: PAGE, cursor } },
                signal,
              }),
            )
          : call(() =>
              api.GET("/api/v1/auth/sessions", {
                params: { query: { limit: PAGE, cursor } },
                signal,
              }),
            ),
      ),
  });
}

/** Signs one device out (never this one: that is the regular sign-out). */
export function useEndSession(userId?: string) {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: string) =>
      userId
        ? call(() =>
            api.DELETE("/api/v1/users/{user_id}/sessions/{session_id}", {
              params: { path: { user_id: userId, session_id: sessionId } },
            }),
          )
        : call(() =>
            api.DELETE("/api/v1/auth/sessions/{session_id}", {
              params: { path: { session_id: sessionId } },
            }),
          ),
    onSettled: () =>
      queryClient.invalidateQueries({
        queryKey: userId ? accountKeys.userSessions(userId) : accountKeys.ownSessions,
      }),
  });
}

// Profiles ------------------------------------------------------------------------------

/** The profiles of the signed-in account without `userId`, of another account with it. */
export function useManagedProfiles(userId?: string) {
  const api = useApi();
  return useQuery({
    queryKey: userId ? accountKeys.userProfiles(userId) : authKeys.profiles,
    queryFn: async ({ signal }) =>
      userId
        ? call(() =>
            api.GET("/api/v1/users/{user_id}/profiles", {
              params: { path: { user_id: userId } },
              signal,
            }),
          )
        : call(() => api.GET("/api/v1/profiles", { signal })),
    select: (page) => page.items,
  });
}

/** Every cached list a profile can appear in: the account's own and the administrators'. */
async function refreshProfiles(queryClient: QueryClient) {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: authKeys.profiles }),
    queryClient.invalidateQueries({
      predicate: (query) => query.queryKey[0] === "users" && query.queryKey[2] === "profiles",
    }),
  ]);
}

export function useCreateProfile(userId?: string) {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (profile: NewProfile) =>
      userId
        ? call(() =>
            api.POST("/api/v1/users/{user_id}/profiles", {
              params: { path: { user_id: userId } },
              body: profile,
            }),
          )
        : call(() => api.POST("/api/v1/profiles", { body: profile })),
    onSuccess: () => refreshProfiles(queryClient),
  });
}

export function useUpdateProfile() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ profileId, changes }: { profileId: string; changes: ProfileChanges }) =>
      call(() =>
        api.PATCH("/api/v1/profiles/{profile_id}", {
          params: { path: { profile_id: profileId } },
          body: changes,
        }),
      ),
    onSuccess: () => refreshProfiles(queryClient),
  });
}

export function useDeleteProfile() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (profileId: string) =>
      call(() =>
        api.DELETE("/api/v1/profiles/{profile_id}", {
          params: { path: { profile_id: profileId } },
        }),
      ),
    onSuccess: () => refreshProfiles(queryClient),
  });
}

/** Sets a profile's PIN, or removes it with `pin: null`. Needs a recent password entry. */
export function useProfilePin() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ profileId, pin }: { profileId: string; pin: string | null }) =>
      pin === null
        ? call(() =>
            api.DELETE("/api/v1/profiles/{profile_id}/pin", {
              params: { path: { profile_id: profileId } },
            }),
          )
        : call(() =>
            api.PUT("/api/v1/profiles/{profile_id}/pin", {
              params: { path: { profile_id: profileId } },
              body: { pin },
            }),
          ),
    onSuccess: () => refreshProfiles(queryClient),
  });
}

/**
 * Uploads a profile picture as the raw image body, or removes it with `file: null`. Core
 * checks, cuts and re-encodes it; nothing else of the file is kept.
 */
export function useProfilePicture() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ profileId, file }: { profileId: string; file: Blob | null }) =>
      file === null
        ? call(() =>
            api.DELETE("/api/v1/profiles/{profile_id}/avatar", {
              params: { path: { profile_id: profileId } },
            }),
          )
        : call(() =>
            api.PUT("/api/v1/profiles/{profile_id}/avatar", {
              params: { path: { profile_id: profileId } },
              // The schema types the body as a string; the file goes as it is.
              body: file as unknown as string,
              bodySerializer: (body: unknown) => body as Blob,
              headers: { "Content-Type": file.type },
            }),
          ),
    onSuccess: () => refreshProfiles(queryClient),
  });
}
