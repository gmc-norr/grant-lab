import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "./client";
import type { components } from "./schema.gen";

export type ProfileDetail = components["schemas"]["ProfileDetailOut"];
export type ProfileListItem = components["schemas"]["ProfileListItemOut"];
export type ProfileCreateBody = components["schemas"]["ProfileCreateIn"];
export type ProfileUpdateBody = components["schemas"]["ProfileUpdateIn"];

export function useProfilesList() {
  return useQuery({
    queryKey: ["profiles"],
    queryFn: async () => unwrap(await api.GET("/api/profiles", {})),
    retry: false,
  });
}

export function useProfile(id: number, { enabled = true }: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: ["profile", id],
    enabled,
    queryFn: async () =>
      unwrap(await api.GET("/api/profiles/{profile_id}", { params: { path: { profile_id: id } } })),
    retry: false,
    // Poll while the bootstrap job is non-terminal; stop once it settles.
    refetchInterval: (q) => {
      const s = q.state.data?.bootstrap_status;
      return s === "queued" || s === "running" ? 3000 : false;
    },
  });
}

export function useCreateProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: ProfileCreateBody) => unwrap(await api.POST("/api/profiles", { body })),
    // Without this the list served the pre-create cache for 20 s: saving your
    // FIRST profile and going back to /profiles still showed "No profiles yet"
    // and a "Create your first profile" button. `["calls"]` too — the dashboard
    // builds its Profile facet from that response (CallsFilters), so the new
    // profile is missing from the filter as well. `["me-settings"]` too — it
    // carries the digest's subscribable `profiles`, so without it a profile
    // created from /profiles could not be subscribed to from /settings inside
    // App.tsx's 20 s staleTime (review 2026-10-26 A8).
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["profiles"] }),
        qc.invalidateQueries({ queryKey: ["calls"] }),
        qc.invalidateQueries({ queryKey: ["me-settings"] }),
      ]);
    },
  });
}

export function useUpdateProfile(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: ProfileUpdateBody) =>
      unwrap(await api.PUT("/api/profiles/{profile_id}", { params: { path: { profile_id: id } }, body })),
    // `["calls"]` too: an edit re-ranks the profile server-side, and that
    // response carries BOTH the renamed facet entry and `ranking.pending` —
    // which is what puts the feed into "Scoring N calls…" and starts its 5 s
    // poll. Without it an edit showed neither the new name nor that anything
    // was being re-scored (review 2026-10-26 A8).
    onSuccess: () =>
      Promise.all([
        qc.invalidateQueries({ queryKey: ["profile", id] }),
        qc.invalidateQueries({ queryKey: ["profiles"] }),
        qc.invalidateQueries({ queryKey: ["calls"] }),
      ]),
  });
}

// --- sharing: who can see this profile -----------------------------------
//
// All four endpoints are owner/admin-gated: a caller who cannot read the profile
// gets the same 404 the detail route gives, and one who can read but not edit
// gets a 403. So `retry: false` — retrying a deliberate refusal only delays the
// message.

export type ProfileViewer = components["schemas"]["ProfileViewerOut"];
export type ProfileViewers = components["schemas"]["ProfileViewersOut"];
export type ProfileVisibility = components["schemas"]["ProfileVisibilityIn"]["visibility"];

/** GET /api/profiles/{id}/viewers. `enabled` is false while the profile is
 *  org-visible: the list is meaningless then, and asking for it costs a request. */
export function useProfileViewers(id: number, enabled: boolean) {
  return useQuery({
    queryKey: ["profile-viewers", id],
    enabled,
    retry: false,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/profiles/{profile_id}/viewers", {
          params: { path: { profile_id: id } },
        }),
      ),
  });
}

/** Add one viewer BY EMAIL. There is no user picker to offer: the only endpoint
 *  that lists users is admin-only, so a non-admin owner could never learn a
 *  colleague's id. The server answers ONE generic 400 for any address it will not
 *  add — do not translate it into "no such user", which would make this a
 *  directory of who has an account. */
export function useAddProfileViewer(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (email: string) =>
      unwrap(
        await api.POST("/api/profiles/{profile_id}/viewers", {
          params: { path: { profile_id: id } },
          body: { email },
        }),
      ),
    // The response IS the server's viewer list, so seed the cache from it rather
    // than guessing what the write did (the owner's own address is a 200 no-op).
    onSuccess: (data) => {
      qc.setQueryData(["profile-viewers", id], data);
      qc.invalidateQueries({ queryKey: ["profile", id] });
    },
  });
}

/** Reconcile the viewer list to exactly these ids — the removal path. Sends
 *  NOTHING to /visibility: emptying the list leaves a private profile private. */
export function useReplaceProfileViewers(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (userIds: number[]) =>
      unwrap(
        await api.PUT("/api/profiles/{profile_id}/viewers", {
          params: { path: { profile_id: id } },
          body: { user_ids: userIds },
        }),
      ),
    onSuccess: (data) => {
      qc.setQueryData(["profile-viewers", id], data);
      qc.invalidateQueries({ queryKey: ["profile", id] });
    },
  });
}

// --- handing a profile over: an offer the recipient accepts ---------------
//
// The owner (or an admin) offers and withdraws; NOTHING about the profile
// changes until the recipient accepts. The recipient answers from their
// Profiles page, where `GET /api/profiles` lists `incoming_offers`.

export type ProfileOffer = components["schemas"]["ProfileOfferOut"];
export type IncomingOffer = components["schemas"]["IncomingOfferOut"];
export type ProfileOfferBody = components["schemas"]["ProfileOfferIn"];

/** POST /api/profiles/{id}/offer. The profile detail carries the offer, so it
 *  is the one cache that goes stale: nothing else changed. */
export function useOfferProfile(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: ProfileOfferBody) =>
      unwrap(
        await api.POST("/api/profiles/{profile_id}/offer", {
          params: { path: { profile_id: id } },
          body,
        }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["profile", id] }),
  });
}

/** DELETE /api/profiles/{id}/offer?offer_id=…. Takes the id of the offer the
 *  card SHOWS, so a stale tab cannot take back a newer offer. */
export function useWithdrawProfileOffer(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (offerId: number) =>
      unwrap(
        await api.DELETE("/api/profiles/{profile_id}/offer", {
          params: { path: { profile_id: id }, query: { offer_id: offerId } },
        }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["profile", id] }),
  });
}

/** POST /api/profile-offers/{offer_id}/accept. Ownership moves, so every
 *  cache that names the caller's profiles goes stale: the list (and its
 *  incoming offers), the profile itself, the dashboard's Profile facet
 *  (built from ["calls"]) and the digest's subscription list.
 *
 *  Navigate after an accept from the PAGE that calls this (ProfilesList),
 *  never from a per-call onSuccess inside the offer's card: the awaited
 *  refetch below removes that card, and TanStack Query skips a per-call
 *  onSuccess once its component has unmounted (outside review 2026-12-07). */
export function useAcceptProfileOffer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (offerId: number) =>
      unwrap(
        await api.POST("/api/profile-offers/{offer_id}/accept", {
          params: { path: { offer_id: offerId } },
        }),
      ),
    onSuccess: (out) =>
      Promise.all([
        qc.invalidateQueries({ queryKey: ["profiles"] }),
        qc.invalidateQueries({ queryKey: ["profile", out.profile_id] }),
        qc.invalidateQueries({ queryKey: ["calls"] }),
        qc.invalidateQueries({ queryKey: ["me-settings"] }),
      ]),
  });
}

/** POST /api/profile-offers/{offer_id}/decline. Only the list changes. */
export function useDeclineProfileOffer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (offerId: number) =>
      unwrap(
        await api.POST("/api/profile-offers/{offer_id}/decline", {
          params: { path: { offer_id: offerId } },
        }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["profiles"] }),
  });
}

export function useSetProfileVisibility(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (visibility: ProfileVisibility) =>
      unwrap(
        await api.PUT("/api/profiles/{profile_id}/visibility", {
          params: { path: { profile_id: id } },
          body: { visibility },
        }),
      ),
    // ["profiles"] too: going private can drop a profile out of a colleague's
    // list, and the list is what they navigate from.
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["profile", id] });
      qc.invalidateQueries({ queryKey: ["profiles"] });
    },
  });
}

export type ProfileFunder = components["schemas"]["FunderOut"];

export function useProfileFunders(id: number) {
  return useQuery({
    queryKey: ["profile-funders", id],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/profiles/{profile_id}/funders", { params: { path: { profile_id: id } } }),
      ),
    retry: false,
  });
}

// ONE funder per request, never the whole list: a whole list built from this
// tab's cache would undo a switch made in another tab (plan review 2026-12-04).
export function useSetProfileFunder(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ slug, included }: { slug: string; included: boolean }) =>
      unwrap(
        await api.PUT("/api/profiles/{profile_id}/funders/{slug}", {
          params: { path: { profile_id: id, slug } },
          body: { included },
        }),
      ),
    onSuccess: (data) => {
      qc.setQueryData(["profile-funders", id], data);
      // What a switch changes for this profile: its feed and scoring banner
      // (GET /api/calls) and its rail counts. Prefix match on the counts key,
      // which is ["decision-counts", id, filters] (api/decisions.ts).
      qc.invalidateQueries({ queryKey: ["calls"] });
      qc.invalidateQueries({ queryKey: ["decision-counts", id] });
    },
  });
}
