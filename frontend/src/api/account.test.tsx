import { QueryClient } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { queryWrapper } from "../test-utils";
import * as clientMod from "./client";
import {
  useAccountSettings,
  useChangePassword,
  useSaveApiKey,
  useSaveSubscriptions,
  useUpdateName,
} from "./account";

afterEach(() => {
  vi.restoreAllMocks();
});

const SETTINGS = {
  name: "Pär", email: "p@umu.se", is_admin: false,
  google_oidc_enabled: false, google_linked: false, has_password: true, profiles: [],
};

it("useAccountSettings GETs /api/me/settings and unwraps", async () => {
  const get = vi.spyOn(clientMod.api, "GET").mockResolvedValue({ data: SETTINGS, error: undefined } as never);
  const qc = new QueryClient();
  const { result } = renderHook(() => useAccountSettings(), { wrapper: queryWrapper(qc) });
  await waitFor(() => expect(result.current.isSuccess).toBe(true));
  expect(result.current.data).toEqual(SETTINGS);
  expect(get).toHaveBeenCalledWith("/api/me/settings", {});
});

it("useUpdateName POSTs the name + invalidates ['me-settings']", async () => {
  const post = vi.spyOn(clientMod.api, "POST").mockResolvedValue({ data: { name: "New" }, error: undefined } as never);
  const qc = new QueryClient();
  const invalidate = vi.spyOn(qc, "invalidateQueries");
  const { result } = renderHook(() => useUpdateName(), { wrapper: queryWrapper(qc) });
  await result.current.mutateAsync("New");
  expect(post).toHaveBeenCalledWith("/api/me/name", { body: { name: "New" } });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["me-settings"] });
});

it("useChangePassword POSTs both passwords", async () => {
  const post = vi.spyOn(clientMod.api, "POST").mockResolvedValue({ data: { ok: true }, error: undefined } as never);
  const qc = new QueryClient();
  const { result } = renderHook(() => useChangePassword(), { wrapper: queryWrapper(qc) });
  await result.current.mutateAsync({ current_password: "a", new_password: "blonglongpass" });
  expect(post).toHaveBeenCalledWith("/api/me/password", {
    body: { current_password: "a", new_password: "blonglongpass" },
  });
});

it("useSaveSubscriptions PUTs the id set + invalidates ['me-settings']", async () => {
  const put = vi.spyOn(clientMod.api, "PUT").mockResolvedValue({ data: { subscribed: [1] }, error: undefined } as never);
  const qc = new QueryClient();
  const invalidate = vi.spyOn(qc, "invalidateQueries");
  const { result } = renderHook(() => useSaveSubscriptions(), { wrapper: queryWrapper(qc) });
  await result.current.mutateAsync([1]);
  expect(put).toHaveBeenCalledWith("/api/me/subscriptions", { body: { profile_ids: [1] } });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["me-settings"] });
});

const KEY_SUMMARY = {
  last4: "ab12", status: "working",
  checked_at: "2026-12-04T09:00:00Z", updated_at: "2026-12-04T09:00:00Z",
};

it("useSaveApiKey does not invent settings when none are cached", async () => {
  // Only the summary is written into an EXISTING settings entry; with nothing
  // cached there is nothing to patch, and the next GET fills it in.
  vi.spyOn(clientMod.api, "PUT").mockResolvedValue({ data: KEY_SUMMARY, error: undefined } as never);
  const qc = new QueryClient();
  const { result } = renderHook(() => useSaveApiKey(), { wrapper: queryWrapper(qc) });
  let ok: boolean | undefined;
  await act(async () => { ok = await result.current.save("sk-ant-api03-SECRETSECRETSECRETSECRETab12"); });
  expect(ok).toBe(true);
  expect(qc.getQueryData(["me-settings"])).toBeUndefined();
  expect(result.current.isPending).toBe(false);
  expect(result.current.error).toBeNull();
});

it("useSaveApiKey reports a refusal, then clears it on the next try", async () => {
  const put = vi.spyOn(clientMod.api, "PUT").mockResolvedValueOnce({
    error: { error: { code: "bad_request", message: "Anthropic did not accept this key." } },
  } as never);
  const qc = new QueryClient();
  qc.setQueryData(["me-settings"], { ...SETTINGS, api_key: null });
  const { result } = renderHook(() => useSaveApiKey(), { wrapper: queryWrapper(qc) });
  let ok: boolean | undefined;
  await act(async () => { ok = await result.current.save("sk-ant-api03-wrongwrongwrongwrongwrong"); });
  expect(ok).toBe(false);
  expect(result.current.error).not.toBeNull();
  expect(result.current.isPending).toBe(false);
  put.mockResolvedValueOnce({ data: KEY_SUMMARY, error: undefined } as never);
  await act(async () => { ok = await result.current.save("sk-ant-api03-SECRETSECRETSECRETSECRETab12"); });
  expect(ok).toBe(true);
  expect(result.current.error).toBeNull();
  expect(qc.getQueryData(["me-settings"])).toMatchObject({ api_key: KEY_SUMMARY });
});
