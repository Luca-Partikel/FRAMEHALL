import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";

import { ApiContext } from "./api-context";
import { handleSignedOut } from "./auth";
import { createApiClient, type ApiClient } from "./client";
import { createQueryClient } from "./query-client";

export interface ApiProviderProps {
  children: ReactNode;
  /** Injected in tests; created once per app otherwise. */
  client?: ApiClient;
  queryClient?: QueryClient;
}

/** Provides the Core API client and the TanStack Query cache to the app. */
export function ApiProvider({ children, client, queryClient }: ApiProviderProps) {
  const [queries] = useState(() => queryClient ?? createQueryClient());
  const [api] = useState(
    () =>
      client ??
      createApiClient({
        onSignedOut: (code) => {
          handleSignedOut(queries, code);
        },
      }),
  );
  return (
    <ApiContext.Provider value={api}>
      <QueryClientProvider client={queries}>{children}</QueryClientProvider>
    </ApiContext.Provider>
  );
}
