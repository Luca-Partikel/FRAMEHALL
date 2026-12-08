import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApi } from "./api-context";
import { call } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type Provider = Schemas["SourceProviderOut"];
export type SourceTask = Schemas["SourceTaskOut"];
export type FoundItem = Schemas["SourceItemOut"];
export type Destination = Schemas["SourceDestinationOut"];
export type Download = Schemas["SourceDownloadOut"];
export type NewDownload = Schemas["SourceDownloadIn"];
export type DownloadState = Schemas["SourceDownloadState"];
export type DownloadReason = Schemas["DownloadReason"];
export type RightsBasis = Schemas["RightsBasis"];
export type SearchTerms = Schemas["SourceSearchTerms"];
export type Subscription = Schemas["SourceSubscriptionOut"];
export type NewSubscription = Schemas["SourceSubscriptionIn"];
export type SubscriptionChanges = Schemas["SourceSubscriptionPatch"];
export type SubscriptionItem = Schemas["SourceSubscriptionItemOut"];
export type SubscriptionItemState = Schemas["ItemState"];
export type ImportMode = Schemas["ImportMode"];

export const RIGHTS_BASES: readonly RightsBasis[] = ["rights_holder", "written_permission"];
/** Core's limits (docs/sources/API.md, section 3). */
export const URL_MAX = 2048;
export const SEARCH_TEXT_MAX = 200;

/** How often Studio asks again while a lookup, download or check is under way. */
const TASK_POLL_MS = 1000;
const DOWNLOAD_POLL_MS = 2000;
const CHECK_POLL_MS = 3000;
const PAGE = 100;

export const sourceKeys = {
  all: ["sources"] as const,
  providers: ["sources", "providers"] as const,
  task: (taskId: string) => ["sources", "tasks", taskId] as const,
  destinations: ["sources", "destinations"] as const,
  downloads: ["sources", "downloads"] as const,
  subscriptions: ["sources", "subscriptions"] as const,
  subscription: (id: string) => ["sources", "subscriptions", id] as const,
  subscriptionItems: (id: string, states: readonly SubscriptionItemState[], checkedAt: string) =>
    ["sources", "subscriptions", id, "items", checkedAt, ...states] as const,
};

export function isTaskDone(task: SourceTask): boolean {
  return task.state === "succeeded" || task.state === "failed";
}

/** Downloads that move on their own: Studio keeps them fresh. */
export function isDownloadActive(download: Download): boolean {
  return download.state === "queued" || download.state === "running";
}

// Providers ------------------------------------------------------------------------------

export function useProviders() {
  const api = useApi();
  return useQuery({
    queryKey: sourceKeys.providers,
    queryFn: ({ signal }) => call(() => api.GET("/api/v1/sources/providers", { signal })),
  });
}

function useProviderUpdate<V>(run: (variables: V) => Promise<Provider>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSuccess: (provider) => {
      queryClient.setQueryData<Provider[]>(sourceKeys.providers, (list) =>
        list?.map((entry) => (entry.id === provider.id ? provider : entry)),
      );
    },
  });
}

export function useProviderEnabled() {
  const api = useApi();
  return useProviderUpdate(({ providerId, enabled }: { providerId: string; enabled: boolean }) =>
    call(() =>
      enabled
        ? api.POST("/api/v1/sources/providers/{provider_id}/enable", {
            params: { path: { provider_id: providerId } },
          })
        : api.POST("/api/v1/sources/providers/{provider_id}/disable", {
            params: { path: { provider_id: providerId } },
          }),
    ),
  );
}

export function useProviderConfig() {
  const api = useApi();
  return useProviderUpdate(
    ({ providerId, config }: { providerId: string; config: Record<string, unknown> }) =>
      call(() =>
        api.PUT("/api/v1/sources/providers/{provider_id}/config", {
          params: { path: { provider_id: providerId } },
          body: config,
        }),
      ),
  );
}

/** Confirms (or withdraws) that copies are made for private use only. */
export function usePrivateCopy() {
  const api = useApi();
  return useProviderUpdate(({ providerId, confirm }: { providerId: string; confirm: boolean }) =>
    call(() =>
      confirm
        ? api.POST("/api/v1/sources/providers/{provider_id}/private-copy", {
            params: { path: { provider_id: providerId } },
            body: { private_use: true },
          })
        : api.DELETE("/api/v1/sources/providers/{provider_id}/private-copy", {
            params: { path: { provider_id: providerId } },
          }),
    ),
  );
}

/** Starts a provider's self-test or film-list refresh; answers the task to follow. */
export function useProviderTask() {
  const api = useApi();
  return useMutation({
    mutationFn: ({ providerId, kind }: { providerId: string; kind: "test" | "refresh" }) =>
      call(() =>
        kind === "test"
          ? api.POST("/api/v1/sources/providers/{provider_id}/test", {
              params: { path: { provider_id: providerId } },
            })
          : api.POST("/api/v1/sources/providers/{provider_id}/refresh", {
              params: { path: { provider_id: providerId } },
            }),
      ),
  });
}

// Lookups --------------------------------------------------------------------------------

export type LookupRequest =
  | { kind: "url"; url: string }
  | { kind: "search"; provider_id: string; query: SearchTerms; cursor?: string | null };

export function useStartLookup() {
  const api = useApi();
  return useMutation({
    mutationFn: (lookup: LookupRequest) =>
      call(() => api.POST("/api/v1/sources/lookups", { body: lookup })),
  });
}

/** A lookup, test or refresh; asked again every second until it is done. */
export function useTask(taskId: string | null) {
  const api = useApi();
  return useQuery({
    queryKey: sourceKeys.task(taskId ?? ""),
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/sources/tasks/{task_id}", {
          params: { path: { task_id: taskId ?? "" } },
          signal,
        }),
      ),
    enabled: taskId !== null,
    refetchInterval: (query) =>
      query.state.data && isTaskDone(query.state.data) ? false : TASK_POLL_MS,
    staleTime: Infinity,
  });
}

// Downloads ------------------------------------------------------------------------------

export function useDestinations() {
  const api = useApi();
  return useQuery({
    queryKey: sourceKeys.destinations,
    queryFn: ({ signal }) => call(() => api.GET("/api/v1/sources/destinations", { signal })),
    staleTime: 0,
  });
}

/** The newest downloads. Refreshes itself while any waits or runs. */
export function useDownloads() {
  const api = useApi();
  return useQuery({
    queryKey: sourceKeys.downloads,
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/sources/downloads", { params: { query: { limit: PAGE } }, signal }),
      ),
    refetchInterval: (query) =>
      query.state.data?.items.some(isDownloadActive) ? DOWNLOAD_POLL_MS : false,
  });
}

export function useCreateDownload() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (download: NewDownload) =>
      call(() => api.POST("/api/v1/sources/downloads", { body: download })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: sourceKeys.downloads }),
  });
}

export type DownloadAction = "pause" | "resume" | "cancel" | "retry";

export function useDownloadAction() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ downloadId, action }: { downloadId: string; action: DownloadAction }) => {
      const params = { params: { path: { download_id: downloadId } } };
      return call(() => {
        switch (action) {
          case "pause":
            return api.POST("/api/v1/sources/downloads/{download_id}/pause", params);
          case "resume":
            return api.POST("/api/v1/sources/downloads/{download_id}/resume", params);
          case "cancel":
            return api.POST("/api/v1/sources/downloads/{download_id}/cancel", params);
          case "retry":
            return api.POST("/api/v1/sources/downloads/{download_id}/retry", params);
        }
      });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: sourceKeys.downloads }),
  });
}

// Subscriptions --------------------------------------------------------------------------

export function useSubscriptions() {
  const api = useApi();
  return useQuery({
    queryKey: sourceKeys.subscriptions,
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/sources/subscriptions", { params: { query: { limit: PAGE } }, signal }),
      ),
  });
}

/** One subscription; asked again every few seconds while it is being checked. */
export function useSubscription(subscriptionId: string) {
  const api = useApi();
  return useQuery({
    queryKey: sourceKeys.subscription(subscriptionId),
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/sources/subscriptions/{subscription_id}", {
          params: { path: { subscription_id: subscriptionId } },
          signal,
        }),
      ),
    refetchInterval: (query) => (query.state.data?.checking ? CHECK_POLL_MS : false),
  });
}

/**
 * A subscription's items. Asked again while a check runs, and once more when a check
 * finished (`last_checked_at` is part of the key).
 */
export function useSubscriptionItems(
  subscription: Subscription,
  states: readonly SubscriptionItemState[],
) {
  const api = useApi();
  const subscriptionId = subscription.id;
  const checking = subscription.checking;
  return useQuery({
    queryKey: sourceKeys.subscriptionItems(
      subscriptionId,
      states,
      subscription.last_checked_at ?? "",
    ),
    queryFn: ({ signal }) =>
      call(() =>
        api.GET("/api/v1/sources/subscriptions/{subscription_id}/items", {
          params: {
            path: { subscription_id: subscriptionId },
            query: { limit: PAGE, state: states.length > 0 ? [...states] : undefined },
          },
          signal,
        }),
      ),
    refetchInterval: checking ? CHECK_POLL_MS : false,
    // The list stays on screen while the next one loads (after a check or a filter change).
    placeholderData: keepPreviousData,
  });
}

export function useCreateSubscription() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (subscription: NewSubscription) =>
      call(() => api.POST("/api/v1/sources/subscriptions", { body: subscription })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: sourceKeys.subscriptions }),
  });
}

export function useUpdateSubscription(subscriptionId: string) {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (changes: SubscriptionChanges) =>
      call(() =>
        api.PATCH("/api/v1/sources/subscriptions/{subscription_id}", {
          params: { path: { subscription_id: subscriptionId } },
          body: changes,
        }),
      ),
    onSuccess: async (subscription) => {
      queryClient.setQueryData(sourceKeys.subscription(subscriptionId), subscription);
      await queryClient.invalidateQueries({ queryKey: sourceKeys.subscriptions, exact: true });
    },
  });
}

export function useCheckSubscription(subscriptionId: string) {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () =>
      call(() =>
        api.POST("/api/v1/sources/subscriptions/{subscription_id}/check", {
          params: { path: { subscription_id: subscriptionId } },
        }),
      ),
    onSuccess: (subscription) => {
      queryClient.setQueryData(sourceKeys.subscription(subscriptionId), subscription);
    },
  });
}

export function useDeleteSubscription() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (subscriptionId: string) =>
      call(() =>
        api.DELETE("/api/v1/sources/subscriptions/{subscription_id}", {
          params: { path: { subscription_id: subscriptionId } },
        }),
      ),
    // Only the list: the deleted subscription's page is still open until Studio leaves it.
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: sourceKeys.subscriptions, exact: true }),
  });
}

export function useSubscriptionItemAction(subscriptionId: string) {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ itemId, action }: { itemId: string; action: "select" | "skip" }) => {
      const params = { params: { path: { subscription_id: subscriptionId, item_id: itemId } } };
      return call(() =>
        action === "select"
          ? api.POST(
              "/api/v1/sources/subscriptions/{subscription_id}/items/{item_id}/select",
              params,
            )
          : api.POST(
              "/api/v1/sources/subscriptions/{subscription_id}/items/{item_id}/skip",
              params,
            ),
      );
    },
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: sourceKeys.subscription(subscriptionId) }),
        queryClient.invalidateQueries({ queryKey: sourceKeys.downloads }),
      ]),
  });
}
