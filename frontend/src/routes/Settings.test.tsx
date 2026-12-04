import { fireEvent, screen, waitFor } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";

import type { AccountSettings } from "../api/account";
import * as clientMod from "../api/client";
import { renderWithProviders } from "../test-utils";
import { Settings } from "./Settings";

afterEach(() => { vi.restoreAllMocks(); });

const SETTINGS: AccountSettings = {
  name: "Pär", email: "p@umu.se", is_admin: false,
  google_oidc_enabled: true, google_linked: false, has_password: true,
  digest_email_enabled: true,
  profiles: [
    { id: 1, name: "Group A", subscribed: true },
    { id: 2, name: "Group B", subscribed: false },
  ],
  api_key: null, api_key_storage_enabled: true,
};

function mockGet(payload: AccountSettings = SETTINGS) {
  return vi.spyOn(clientMod.api, "GET").mockResolvedValue({ data: payload, error: undefined } as never);
}

it("preserves settings and reports failed name and subscription saves", async () => {
  mockGet();
  const failure = { error: { error: { code: "internal_error", message: "Service unavailable" } } };
  vi.spyOn(clientMod.api, "POST").mockResolvedValue(failure as never);
  vi.spyOn(clientMod.api, "PUT").mockResolvedValue(failure as never);
  renderWithProviders(<Settings />);
  fireEvent.change(await screen.findByDisplayValue("Pär"), { target: { value: "Keep this name" } });
  fireEvent.click(screen.getByRole("button", { name: "Save name" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Service unavailable");
  expect(screen.getByDisplayValue("Keep this name")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Save subscriptions" }));
  await waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(2));
  expect(screen.getByRole("checkbox", { name: "Group A" })).toBeChecked();
});

it("renders the sections from the settings read-model", async () => {
  mockGet();
  renderWithProviders(<Settings />);
  expect(await screen.findByDisplayValue("Pär")).toBeInTheDocument();
  expect(screen.getByText("p@umu.se")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /change password/i })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /google sign-in/i })).toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: /Group A/ })).toBeChecked();
  expect(screen.getByRole("checkbox", { name: /Group B/ })).not.toBeChecked();
});

it("hides the password + google sections when the flags are off", async () => {
  mockGet({ ...SETTINGS, has_password: false, google_oidc_enabled: false });
  renderWithProviders(<Settings />);
  await screen.findByDisplayValue("Pär");
  expect(screen.queryByRole("heading", { name: /change password/i })).toBeNull();
  expect(screen.queryByRole("heading", { name: /google sign-in/i })).toBeNull();
});

it("saves the display name", async () => {
  mockGet();
  const post = vi.spyOn(clientMod.api, "POST").mockResolvedValue({ data: { name: "New" }, error: undefined } as never);
  renderWithProviders(<Settings />);
  fireEvent.change(await screen.findByDisplayValue("Pär"), { target: { value: "New" } });
  fireEvent.click(screen.getByRole("button", { name: /save name/i }));
  await waitFor(() => expect(post).toHaveBeenCalledWith("/api/me/name", { body: { name: "New" } }));
});

it("changes the password and shows success; surfaces an error", async () => {
  mockGet();
  const post = vi.spyOn(clientMod.api, "POST").mockResolvedValue({ data: { ok: true }, error: undefined } as never);
  renderWithProviders(<Settings />);
  await screen.findByDisplayValue("Pär");
  fireEvent.change(screen.getByLabelText(/current password/i), { target: { value: "old" } });
  fireEvent.change(screen.getByLabelText(/new password/i), { target: { value: "newlongpassword" } });
  fireEvent.click(screen.getByRole("button", { name: /change password/i }));
  await waitFor(() => expect(post).toHaveBeenCalledWith("/api/me/password", {
    body: { current_password: "old", new_password: "newlongpassword" },
  }));
  expect(await screen.findByText(/password changed/i)).toBeInTheDocument();
});

it("shows the password error message from the envelope", async () => {
  mockGet();
  vi.spyOn(clientMod.api, "POST").mockResolvedValue({
    data: undefined,
    error: { error: { code: "bad_request", message: "current password is incorrect" } },
  } as never);
  renderWithProviders(<Settings />);
  await screen.findByDisplayValue("Pär");
  fireEvent.change(screen.getByLabelText(/current password/i), { target: { value: "x" } });
  fireEvent.change(screen.getByLabelText(/new password/i), { target: { value: "newlongpassword" } });
  fireEvent.click(screen.getByRole("button", { name: /change password/i }));
  expect(await screen.findByText(/current password is incorrect/i)).toBeInTheDocument();
});

it("saves subscriptions as the checked profile id set", async () => {
  mockGet();
  const put = vi.spyOn(clientMod.api, "PUT").mockResolvedValue({ data: { subscribed: [1, 2] }, error: undefined } as never);
  renderWithProviders(<Settings />);
  fireEvent.click(await screen.findByRole("checkbox", { name: /Group B/ }));
  fireEvent.click(screen.getByRole("button", { name: /save subscriptions/i }));
  await waitFor(() => expect(put).toHaveBeenCalledWith("/api/me/subscriptions", { body: { profile_ids: [1, 2] } }));
});

it("reconciles subscriptions checked-set from the server response after save", async () => {
  // Scenario: profile 1 is currently subscribed, profile 2 is not. The server
  // returns { subscribed: [2] } (profile 1 was deactivated between load and save).
  // The checkbox state must reflect the server's authoritative answer, not the
  // client's local set.
  mockGet();
  vi.spyOn(clientMod.api, "PUT").mockResolvedValue({ data: { subscribed: [2] }, error: undefined } as never);
  renderWithProviders(<Settings />);
  await screen.findByRole("checkbox", { name: /Group A/ }); // wait for load
  fireEvent.click(screen.getByRole("button", { name: /save subscriptions/i }));
  // After the response, Group A (id=1) should be UNCHECKED (server dropped it)
  // and Group B (id=2) should be CHECKED (server confirmed it).
  await waitFor(() =>
    expect(screen.getByRole("checkbox", { name: /Group A/ })).not.toBeChecked(),
  );
  expect(screen.getByRole("checkbox", { name: /Group B/ })).toBeChecked();
});

// Gate 14 — the UI half of gate 11b. The picker is a pure PROJECTION of
// GET /me/settings: it renders every profile the endpoint returns and finds
// profiles nowhere else, so an unreadable profile the server withheld cannot
// reappear here. This gate mocks the API, so it is honest about what it does
// NOT cover: mutation V20c (get_settings returns every active profile again)
// leaves it GREEN — the leak is in the JSON, and tests/test_profile_access_digest.py
// ::test_gate11b_the_settings_payload_offers_only_readable_profiles is what catches it.
it("offers only the profiles the settings payload returned", async () => {
  mockGet({
    ...SETTINGS,
    profiles: [{ id: 1, name: "P Org Wide", subscribed: false }],
  });
  renderWithProviders(<Settings />);
  expect(await screen.findByRole("checkbox", { name: /P Org Wide/ })).not.toBeChecked();
  expect(screen.queryByRole("checkbox", { name: /P Private Secret/ })).toBeNull();
  expect(screen.queryByText(/P Private Secret/)).toBeNull();
  expect(screen.getAllByRole("checkbox")).toHaveLength(1);
});

it("promises the Monday email only when the digest will really be sent", async () => {
  // UX review 2026-10-31: the promise showed on an install with no email at all.
  mockGet({ ...SETTINGS, digest_email_enabled: false });
  const { container } = renderWithProviders(<Settings />);
  expect(await screen.findByText(/Email delivery is not yet enabled/)).toBeInTheDocument();
  expect(screen.queryByText(/whose Monday-morning digest you want emailed to you/)).toBeNull();
  // The choices stay: they are saved for when email is switched on.
  expect(container.querySelectorAll('input[type="checkbox"]')).toHaveLength(2);
});

it("with email on, makes the Monday promise and no 'not switched on' note", async () => {
  mockGet();
  renderWithProviders(<Settings />);
  expect(await screen.findByText(/whose Monday-morning digest you want emailed to you/)).toBeInTheDocument();
  expect(screen.queryByText(/not switched on yet/)).toBeNull();
});

const SAVED: NonNullable<AccountSettings["api_key"]> = {
  last4: "ab12", status: "working",
  checked_at: "2026-12-04T09:00:00Z", updated_at: "2026-12-04T09:00:00Z",
};
const TYPED = "sk-ant-api03-SECRETSECRETSECRETSECRETab12";

it("saves a key, clears the field, and keeps the key out of every cache", async () => {
  mockGet();
  const put = vi.spyOn(clientMod.api, "PUT").mockResolvedValue({ data: SAVED, error: undefined } as never);
  const queryClient = new QueryClient();
  renderWithProviders(<Settings />, { queryClient });
  const input = await screen.findByLabelText(/your key/i);
  fireEvent.change(input, { target: { value: TYPED } });
  fireEvent.click(screen.getByRole("button", { name: /check and save key/i }));
  await waitFor(() =>
    expect(put).toHaveBeenCalledWith("/api/me/api-key", { body: { api_key: TYPED } }),
  );
  await waitFor(() => expect(input).not.toBeInTheDocument());
  expect(await screen.findByText(/sk-ant-…ab12/)).toBeInTheDocument();
  expect(document.body.textContent).not.toContain("SECRETSECRET");
  const cached = JSON.stringify([
    queryClient.getMutationCache().getAll().map((m) => m.state),
    queryClient.getQueryCache().getAll().map((q) => q.state.data),
  ]);
  expect(cached).not.toContain("SECRETSECRET");
});

it("shows a saved key as last four with Replace and Delete", async () => {
  mockGet({ ...SETTINGS, api_key: SAVED });
  renderWithProviders(<Settings />);
  expect(await screen.findByText(/sk-ant-…ab12/)).toBeInTheDocument();
  expect(screen.getByText(/working/i)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /replace key/i })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /delete key/i })).toBeInTheDocument();
  expect(screen.queryByLabelText(/your key/i)).toBeNull();
});

it("deletes a key after confirming", async () => {
  // The first read has the key; the refresh after the delete does not.
  const get = mockGet({ ...SETTINGS, api_key: SAVED });
  get.mockResolvedValue({ data: { ...SETTINGS, api_key: null }, error: undefined } as never);
  get.mockResolvedValueOnce({ data: { ...SETTINGS, api_key: SAVED }, error: undefined } as never);
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const del = vi.spyOn(clientMod.api, "DELETE").mockResolvedValue({ data: { deleted: true }, error: undefined } as never);
  renderWithProviders(<Settings />);
  fireEvent.click(await screen.findByRole("button", { name: /delete key/i }));
  await waitFor(() => expect(del).toHaveBeenCalledWith("/api/me/api-key", {}));
  // What the user sees after Delete: the empty form, and no saved key.
  expect(await screen.findByLabelText(/your key/i)).toBeInTheDocument();
  expect(screen.queryByText(/sk-ant-…ab12/)).toBeNull();
});

it("Cancel after a refused replace clears the stale error and keeps the saved key", async () => {
  mockGet({ ...SETTINGS, api_key: SAVED });
  vi.spyOn(clientMod.api, "PUT").mockResolvedValue({
    error: { error: { code: "bad_request", message: "Anthropic did not accept this key." } },
  } as never);
  renderWithProviders(<Settings />);
  fireEvent.click(await screen.findByRole("button", { name: /replace key/i }));
  fireEvent.change(screen.getByLabelText(/your new key/i), { target: { value: "sk-ant-api03-wrongwrongwrongwrongwrong" } });
  fireEvent.click(screen.getByRole("button", { name: /check and save key/i }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Anthropic did not accept this key.");
  fireEvent.click(screen.getByRole("button", { name: /cancel/i }));
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByText(/sk-ant-…ab12/)).toBeInTheDocument();
});

it("shows the server's refusal and keeps what was typed", async () => {
  mockGet();
  vi.spyOn(clientMod.api, "PUT").mockResolvedValue({
    error: { error: { code: "bad_request", message: "Anthropic did not accept this key." } },
  } as never);
  renderWithProviders(<Settings />);
  const input = await screen.findByLabelText(/your key/i);
  fireEvent.change(input, { target: { value: "sk-ant-api03-wrongwrongwrongwrongwrong" } });
  fireEvent.click(screen.getByRole("button", { name: /check and save key/i }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Anthropic did not accept this key.");
  expect(input).toHaveValue("sk-ant-api03-wrongwrongwrongwrongwrong");
});

it("says so when the server cannot store keys", async () => {
  mockGet({ ...SETTINGS, api_key_storage_enabled: false });
  renderWithProviders(<Settings />);
  expect(await screen.findByText(/isn't set up on this server/i)).toBeInTheDocument();
  expect(screen.queryByLabelText(/your key/i)).toBeNull();
});

it("still lets you delete a saved key when storage is switched off", async () => {
  // API_KEY_KEK removed after a key was saved: the row is still there, and
  // DELETE needs no master key, so the page must still offer it.
  mockGet({ ...SETTINGS, api_key: SAVED, api_key_storage_enabled: false });
  renderWithProviders(<Settings />);
  expect(await screen.findByText(/sk-ant-…ab12/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /delete key/i })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /replace key/i })).toBeNull();
  expect(screen.getByText(/isn't set up on this server/i)).toBeInTheDocument();
});

it("tells the user to set a spend limit on a separate workspace", async () => {
  mockGet();
  renderWithProviders(<Settings />);
  expect(await screen.findByText(/spend limit/i)).toHaveTextContent(/workspace/i);
});

it("says that saving a key costs nothing yet", async () => {
  mockGet();
  renderWithProviders(<Settings />);
  expect(await screen.findByText(/not used yet/i)).toBeInTheDocument();
});

it("replaces a saved key, and Cancel backs out without sending anything", async () => {
  mockGet({ ...SETTINGS, api_key: SAVED });
  const put = vi.spyOn(clientMod.api, "PUT").mockResolvedValue({
    data: { ...SAVED, last4: "cd34" }, error: undefined,
  } as never);
  renderWithProviders(<Settings />);
  fireEvent.click(await screen.findByRole("button", { name: /replace key/i }));
  fireEvent.change(screen.getByLabelText(/your new key/i), { target: { value: "sk-ant-api03-typedthenabandoned" } });
  fireEvent.click(screen.getByRole("button", { name: /cancel/i }));
  expect(screen.queryByLabelText(/your new key/i)).toBeNull();
  expect(put).not.toHaveBeenCalled();
  // Opening the form again starts empty: Cancel threw the typed text away.
  fireEvent.click(screen.getByRole("button", { name: /replace key/i }));
  const input = screen.getByLabelText(/your new key/i);
  expect(input).toHaveValue("");
  fireEvent.change(input, { target: { value: "sk-ant-api03-NEWNEWNEWNEWNEWNEWcd34" } });
  fireEvent.click(screen.getByRole("button", { name: /check and save key/i }));
  expect(await screen.findByText(/sk-ant-…cd34/)).toBeInTheDocument();
  expect(screen.queryByLabelText(/your new key/i)).toBeNull();
  expect(put).toHaveBeenCalledTimes(1);
});

it("shows a failed delete, and sends nothing when the user says no", async () => {
  mockGet({ ...SETTINGS, api_key: SAVED });
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  const del = vi.spyOn(clientMod.api, "DELETE").mockResolvedValue({
    error: { error: { code: "internal_error", message: "Service unavailable" } },
  } as never);
  renderWithProviders(<Settings />);
  const button = await screen.findByRole("button", { name: /delete key/i });
  fireEvent.click(button);
  expect(del).not.toHaveBeenCalled();
  confirm.mockReturnValue(true);
  fireEvent.click(button);
  expect(await screen.findByRole("alert")).toHaveTextContent("Service unavailable");
  expect(screen.getByText(/sk-ant-…ab12/)).toBeInTheDocument();
  // The mutation runs a tick after the click, so the "no" click is counted
  // here, after both clicks have settled: only the "yes" one may have sent.
  expect(del).toHaveBeenCalledTimes(1);
});
