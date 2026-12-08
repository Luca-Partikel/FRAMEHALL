import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { useApi } from "./api-context";
import { call, send } from "./client";
import { ApiProblem, problemFromResponse } from "./problem";
import { SIGNED_OUT_CODES } from "./session";
import type { components } from "./schema";

export type Me = components["schemas"]["MeResponse"];
export type UserSummary = components["schemas"]["UserSummary"];
export type Profile = components["schemas"]["ProfileOut"];
export type SessionInfo = components["schemas"]["SessionInfo"];
type TokenResponse = components["schemas"]["TokenResponse"];

/** Signing out ended the session at Core. */
export const SIGNED_OUT = "signed-out";
/** Core could not be told: its cookies, and with them the session, may still be valid. */
export const SIGN_OUT_FAILED = "sign-out-failed";

export const authKeys = {
  setup: ["setup"] as const,
  me: ["auth", "me"] as const,
  /**
   * Why the last session ended, for the sign-in page: a Core problem code, or how
   * signing out went (`SIGNED_OUT`, `SIGN_OUT_FAILED`).
   */
  signedOutReason: ["auth", "signed-out-reason"] as const,
  profiles: ["profiles"] as const,
};

const BROWSERS: readonly (readonly [token: string, name: string])[] = [
  ["Edg/", "Edge"],
  ["OPR/", "Opera"],
  ["Firefox/", "Firefox"],
  ["Chrome/", "Chrome"],
  ["Safari/", "Safari"],
];

const SYSTEMS: readonly (readonly [token: string, name: string])[] = [
  ["iPad", "iPadOS"],
  ["iPhone", "iOS"],
  ["Android", "Android"],
  ["Windows", "Windows"],
  ["Mac OS X", "macOS"],
  ["CrOS", "ChromeOS"],
  ["Linux", "Linux"],
];

/** How this browser appears in the session list ("Studio on Firefox, macOS"). */
export function deviceName(userAgent: string = navigator.userAgent): string {
  const browser = BROWSERS.find(([token]) => userAgent.includes(token))?.[1] ?? "a browser";
  const system = SYSTEMS.find(([token]) => userAgent.includes(token))?.[1];
  return system ? `Studio on ${browser}, ${system}` : `Studio on ${browser}`;
}

/** Fields every sign-in style request (login, setup) sends about this client. */
function clientFields() {
  return {
    device_name: deviceName(),
    platform: "web" as const,
    client_version: __STUDIO_VERSION__,
    use_cookies: true,
  };
}

/** Whether Core still needs its first administrator (public). */
export function useSetupStatus() {
  const api = useApi();
  return useQuery({
    queryKey: authKeys.setup,
    queryFn: ({ signal }) => call(() => api.GET("/api/v1/setup", { signal })),
    staleTime: 60_000,
  });
}

/**
 * The signed-in account and session, or `null` when nobody is signed in. Network and
 * server failures stay errors: they say nothing about the session.
 */
export function useMe() {
  const api = useApi();
  return useQuery({
    queryKey: authKeys.me,
    queryFn: async ({ signal }): Promise<Me | null> => {
      const { data, error, response } = await send(() => api.GET("/api/v1/auth/me", { signal }));
      if (data) return data;
      const problem = problemFromResponse(response, error);
      if (response.status === 401 && SIGNED_OUT_CODES.has(problem.code)) return null;
      throw problem;
    },
    staleTime: 60_000,
  });
}

/**
 * Forgets everything that belongs to the session, keeps public server information and
 * marks the session as ended. Without a reason of its own, the reason already recorded
 * stays: requests still running when a session ends report it again.
 */
export function endSession(queryClient: QueryClient, reason?: string) {
  const recorded = reason ?? queryClient.getQueryData<string>(authKeys.signedOutReason);
  queryClient.removeQueries({ predicate: (query) => !isPublicKey(query.queryKey) });
  queryClient.setQueryData(authKeys.me, null);
  if (recorded) queryClient.setQueryData(authKeys.signedOutReason, recorded);
}

/** Codes that mean a session existed and has ended (not a first visit). */
const ENDED_SESSION_CODES = new Set([
  "invalid_token",
  "invalid_refresh_token",
  "refresh_token_reused",
]);

/**
 * Called by the session layer when Core reports that the session is gone. A session that
 * has already ended here keeps the reason recorded then: requests still running when the
 * user signed out report the same ending again.
 */
export function handleSignedOut(queryClient: QueryClient, code: string) {
  const alreadyEnded = queryClient.getQueryData(authKeys.me) === null;
  endSession(queryClient, !alreadyEnded && ENDED_SESSION_CODES.has(code) ? code : undefined);
}

/** Server information and the session query itself survive a sign-out. */
function isPublicKey(key: readonly unknown[]): boolean {
  const [scope, name] = key;
  return (
    scope === "system" ||
    scope === "health" ||
    scope === "setup" ||
    (scope === "auth" && name === "me")
  );
}

function startSession(queryClient: QueryClient, token: TokenResponse) {
  queryClient.removeQueries({ queryKey: authKeys.signedOutReason });
  queryClient.setQueryData<Me>(authKeys.me, { user: token.user, session: token.session });
  queryClient.setQueryData(authKeys.setup, { setup_required: false });
}

export interface SignInInput {
  username: string;
  password: string;
}

export function useSignIn() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: SignInInput) =>
      call(() => api.POST("/api/v1/auth/login", { body: { ...input, ...clientFields() } })),
    onSuccess: (token) => {
      startSession(queryClient, token);
    },
  });
}

export interface SetupInput {
  setupToken: string;
  username: string;
  password: string;
  displayName: string;
}

export function useSetup() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: SetupInput) =>
      call(() =>
        api.POST("/api/v1/setup", {
          body: {
            setup_token: input.setupToken.trim(),
            username: input.username,
            password: input.password,
            display_name: input.displayName.trim() || null,
            ...clientFields(),
          },
        }),
      ),
    onSuccess: (token) => {
      startSession(queryClient, token);
    },
    onError: (error) => {
      if (error instanceof ApiProblem && error.code === "setup_completed") {
        queryClient.setQueryData(authKeys.setup, { setup_required: false });
      }
    },
  });
}

/**
 * Ends the session at Core, then forgets it here. An expired access token is renewed
 * first (session.ts), because Core needs it to end the session.
 *
 * Only Core can clear the HttpOnly session cookies. If it could not be told (network
 * failure, server error, CSRF failure), this tab still forgets the session, but the reason
 * `SIGN_OUT_FAILED` makes the sign-in page say that the session may still be active on
 * this device and offer to try again. A 401 with a signed-out code means the session had
 * already ended, which is a successful sign-out.
 */
export function useSignOut() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => call(() => api.POST("/api/v1/auth/logout")),
    onSettled: (_data, error) => {
      const ended = error === null || isSignedOutProblem(error);
      endSession(queryClient, ended ? SIGNED_OUT : SIGN_OUT_FAILED);
    },
  });
}

function isSignedOutProblem(error: unknown): boolean {
  return error instanceof ApiProblem && error.status === 401 && SIGNED_OUT_CODES.has(error.code);
}

export interface PasswordChangeInput {
  currentPassword: string;
  newPassword: string;
}

export function useChangePassword() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: PasswordChangeInput) =>
      call(() =>
        api.POST("/api/v1/auth/password", {
          body: { current_password: input.currentPassword, new_password: input.newPassword },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: authKeys.me }),
  });
}

/** Confirms the account password in this session (sensitive changes, locked profiles). */
export function useReauthenticate() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (password: string) =>
      call(() => api.POST("/api/v1/auth/reauthenticate", { body: { password } })),
    // A password entry lifts PIN locks: profile states may have changed.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: authKeys.profiles }),
  });
}

/** The signed-in account's profiles. */
export function useProfiles(options: { enabled?: boolean } = {}) {
  const api = useApi();
  return useQuery({
    queryKey: authKeys.profiles,
    queryFn: ({ signal }) => call(() => api.GET("/api/v1/profiles", { signal })),
    select: (page) => page.items,
    enabled: options.enabled ?? true,
  });
}

export interface SelectProfileInput {
  profileId: string;
  pin?: string;
}

export function useSelectProfile() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ profileId, pin }: SelectProfileInput) =>
      call(() =>
        api.POST("/api/v1/profiles/{profile_id}/select", {
          params: { path: { profile_id: profileId } },
          body: { pin: pin ?? null },
        }),
      ),
    onSuccess: async (profile) => {
      queryClient.setQueryData<Me | null>(authKeys.me, (me) =>
        me ? { ...me, session: { ...me.session, profile_id: profile.id } } : me,
      );
      // Everything shown so far was filtered for the previous profile.
      queryClient.removeQueries({
        predicate: (query) =>
          !isPublicKey(query.queryKey) && query.queryKey[0] !== authKeys.profiles[0],
      });
      await queryClient.invalidateQueries({ queryKey: authKeys.profiles });
    },
  });
}

/** Map Core's validation errors (`body.username`) to form field names (`username`). */
export function fieldErrors(error: unknown): Record<string, string> {
  if (!(error instanceof ApiProblem)) return {};
  const result: Record<string, string> = {};
  for (const item of error.errors) {
    const name = item.field.replace(/^body\./, "");
    result[name] ??= item.message;
  }
  return result;
}
