import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import * as clientMod from "../api/client";
import type { ProfileOffer } from "../api/profiles";
import { renderWithProviders } from "../test-utils";
import { ProfileHandoverCard } from "./ProfileHandoverCard";

afterEach(() => {
  vi.restoreAllMocks();
});

const OFFER_PATH = "/api/profiles/{profile_id}/offer";
const PARAMS = { params: { path: { profile_id: 5 } } };
const OPEN: ProfileOffer = {
  id: 21,
  status: "open",
  to_email: "bob@umu.se",
  created_at: "2026-12-07T10:00:00Z",
};

function renderCard({
  outgoingLostRead = false,
  offer = null,
}: { outgoingLostRead?: boolean; offer?: ProfileOffer | null } = {}) {
  return renderWithProviders(
    <ProfileHandoverCard profileId={5} outgoingLostRead={outgoingLostRead} offer={offer} />,
  );
}

it("warns an owner who would lose access once the offer is accepted", () => {
  renderCard({ outgoingLostRead: true });
  expect(screen.getByRole("alert")).toHaveTextContent(/lose access/i);
});

// The field already answers "would THIS caller lose anything" (false for an
// admin owner and for an admin who is not the owner), so the card renders it
// as given and never re-derives "is owner" from can_edit.
it("does not warn when the field says nothing would be lost", () => {
  renderCard({ outgoingLostRead: false });
  expect(screen.queryByRole("alert")).toBeNull();
});

it("sends an offer, and says the profile stays yours until it is accepted", async () => {
  const post = vi.spyOn(clientMod.api, "POST").mockResolvedValue({ data: OPEN, error: undefined } as never);
  renderCard();
  expect(screen.getByText(/stays yours until they accept/i)).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText(/email/i), "bob@umu.se");
  await userEvent.click(screen.getByLabelText(/keep the current owner's read access/i));
  await userEvent.click(screen.getByRole("button", { name: /send offer/i }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(OFFER_PATH, {
      ...PARAMS,
      body: { email: "bob@umu.se", keep_read_access: true },
    }),
  );
});

it("shows an open offer instead of the form, and withdraws it", async () => {
  const del = vi
    .spyOn(clientMod.api, "DELETE")
    .mockResolvedValue({ data: { ...OPEN, status: "withdrawn" }, error: undefined } as never);
  renderCard({ offer: OPEN });
  expect(screen.getByText(/offered to bob@umu\.se/i)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /send offer/i })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: /withdraw offer/i }));
  // The DELETE names the offer shown, not just the profile.
  await waitFor(() =>
    expect(del).toHaveBeenCalledWith(OFFER_PATH, {
      params: { path: { profile_id: 5 }, query: { offer_id: 21 } },
    }),
  );
});

it("tells the sender the last offer was declined, and offers the form again", () => {
  renderCard({ offer: { ...OPEN, status: "declined" } });
  expect(screen.getByText(/bob@umu\.se declined your offer/i)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /send offer/i })).toBeInTheDocument();
});

it("names an already-open offer, and stays generic for every other refusal", async () => {
  const post = vi.spyOn(clientMod.api, "POST");
  post.mockResolvedValueOnce({
    data: undefined,
    error: { error: { code: "conflict", message: "this profile already has an open offer" } },
    response: { status: 409, ok: false },
  } as never);
  renderCard();
  await userEvent.type(screen.getByLabelText(/email/i), "bob@umu.se");
  await userEvent.click(screen.getByRole("button", { name: /send offer/i }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/already has an open offer/i);

  post.mockResolvedValueOnce({
    data: undefined,
    error: { error: { code: "bad_request", message: "could not offer profile" } },
    response: { status: 400, ok: false },
  } as never);
  await userEvent.click(screen.getByRole("button", { name: /send offer/i }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/check the email address/i));
});
