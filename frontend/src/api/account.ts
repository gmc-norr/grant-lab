import { useCallback, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "./client";
import type { components } from "./schema.gen";

export type AccountSettings = components["schemas"]["AccountSettingsOut"];

export function useAccountSettings() {
  return useQuery({
    queryKey: ["me-settings"],
    queryFn: async () => unwrap(await api.GET("/api/me/settings", {})),
    // House pattern (session.ts, calls.ts, editor.ts, …): no retry so an
    // unauthenticated load redirects via unwrap immediately, not after 3 retries.
    retry: false,
  });
}

export function useUpdateName() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (name: string) => unwrap(await api.POST("/api/me/name", { body: { name } })),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["me-settings"] }),
  });
}

export function useChangePassword() {
  return useMutation({
    mutationFn: async (vars: { current_password: string; new_password: string }) =>
      unwrap(await api.POST("/api/me/password", { body: vars })),
  });
}

export function useSaveSubscriptions() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (profile_ids: number[]) =>
      unwrap(await api.PUT("/api/me/subscriptions", { body: { profile_ids } })),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["me-settings"] }),
  });
}

export type ApiKeySummary = components["schemas"]["ApiKeyOut"];

// Not a useMutation, on purpose: TanStack keeps a mutation's variables (here,
// the plaintext key) in the MutationCache after it settles, even after
// reset(). The key goes straight into the request; only the returned summary
// (last four characters) is cached.
export function useSaveApiKey() {
  const qc = useQueryClient();
  const [isPending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const save = useCallback(
    async (apiKey: string): Promise<boolean> => {
      setPending(true);
      setError(null);
      // One return at the end, not one per arm: v8 counts the unreachable
      // spot after a try/finally whose arms both return as a missed branch.
      let ok = false;
      try {
        const summary = unwrap(await api.PUT("/api/me/api-key", { body: { api_key: apiKey } }));
        qc.setQueryData<AccountSettings>(["me-settings"], (old) =>
          old ? { ...old, api_key: summary } : old,
        );
        ok = true;
      } catch (e) {
        setError(e);
      } finally {
        setPending(false);
      }
      return ok;
    },
    [qc],
  );
  // Forget a refusal the user has moved on from (Cancel, Replace).
  const reset = useCallback(() => setError(null), []);
  return { save, isPending, error, reset };
}

export function useDeleteApiKey() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => unwrap(await api.DELETE("/api/me/api-key", {})),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["me-settings"] }),
  });
}
