import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes, useLocation } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";

import * as clientMod from "../api/client";
import { renderWithProviders } from "../test-utils";
import { ProfilesList } from "./ProfilesList";

afterEach(() => {
  vi.restoreAllMocks();
});

function mock(profiles: unknown[]) {
  return vi.spyOn(clientMod.api, "GET").mockResolvedValue({ data: { profiles }, error: undefined } as never);
}

it("renders profile cards with a detail link", async () => {
  mock([{ id: 1, name: "Lab A", kind: "organizational_unit", level: "group", areas_count: 2, budget_currency: "SEK", description: "Imaging.", is_owner: true, can_edit: true }]);
  renderWithProviders(<ProfilesList />);
  const link = await screen.findByRole("link", { name: "Lab A" });
  expect(link).toHaveAttribute("href", "/profiles/1");
  expect(screen.getByText(/2 areas/)).toBeInTheDocument();
});

it("puts each profile's name one heading level below the page title", async () => {
  mock([{ id: 1, name: "Lab A", kind: "organizational_unit", level: "group", areas_count: 2, budget_currency: "SEK", description: "Imaging.", is_owner: true, can_edit: true }]);
  renderWithProviders(<ProfilesList />);
  expect(await screen.findByRole("heading", { level: 2, name: "Lab A" })).toBeInTheDocument();
});

it("puts the empty state's heading one level below the page title", async () => {
  mock([]);
  renderWithProviders(<ProfilesList />);
  expect(await screen.findByRole("heading", { level: 2, name: "No profiles yet" })).toBeInTheDocument();
});

it("renders an empty state with a create link", async () => {
  mock([]);
  renderWithProviders(<ProfilesList />);
  expect(await screen.findByRole("link", { name: /create your first profile/i })).toHaveAttribute("href", "/profiles/new");
});

it("shows a profile's kind as words, not as the enum name", async () => {
  // UX pass 2026-10-31: the card read "organizational_unit · 4 areas · SEK".
  mock([{ id: 1, name: "Lab A", kind: "organizational_unit", level: "group", areas_count: 2, budget_currency: "SEK", description: "", is_owner: true, can_edit: true }]);
  renderWithProviders(<ProfilesList />);
  expect(await screen.findByText(/^Organizational unit · 2 areas · SEK$/)).toBeInTheDocument();
  expect(screen.queryByText(/organizational_unit/)).toBeNull();
});

it("labels each profile Owner or Shared, and offers Edit only where it works", async () => {
  // UX review 2026-10-31: every card offered Edit, and a reader of a shared
  // profile landed on a disabled form with no explanation.
  mock([
    { id: 1, name: "Mine", kind: "individual", level: null, areas_count: 0, budget_currency: null, description: "", is_owner: true, can_edit: true },
    { id: 2, name: "Theirs", kind: "individual", level: null, areas_count: 0, budget_currency: null, description: "", is_owner: false, can_edit: false },
  ]);
  const { container } = renderWithProviders(<ProfilesList />);
  await screen.findByRole("link", { name: "Mine" });
  const cards = [...container.querySelectorAll('[data-field="ownership"]')].map((b) => b.textContent);
  expect(cards).toEqual(["Owner", "Shared"]);
  const edits = screen.getAllByRole("link", { name: "Edit" });
  expect(edits).toHaveLength(1);
  expect(edits[0]).toHaveAttribute("href", "/profiles/1/edit");
});

const INCOMING = {
  id: 11,
  profile_id: 5,
  profile_name: "Pathology AI",
  from_name: "Ana",
  created_at: "2026-12-07T10:00:00Z",
};

function LocationProbe() {
  return <span data-testid="loc">{useLocation().pathname}</span>;
}

function renderListWithRoutes() {
  return renderWithProviders(
    <>
      <Routes>
        <Route path="/profiles" element={<ProfilesList />} />
        <Route path="/profiles/:id" element={<span>profile page</span>} />
      </Routes>
      <LocationProbe />
    </>,
    { route: "/profiles" },
  );
}

it("shows offers for you above the list, even with no profiles yet", async () => {
  vi.spyOn(clientMod.api, "GET").mockResolvedValue({
    data: { profiles: [], incoming_offers: [INCOMING] },
    error: undefined,
  } as never);
  renderWithProviders(<ProfilesList />);
  expect(await screen.findByRole("heading", { level: 2, name: "Offers for you" })).toBeInTheDocument();
  expect(screen.getByText(/Ana wants to hand you the profile/)).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 2, name: "No profiles yet" })).toBeInTheDocument();
});

// Outside review 2026-12-07. The accept hook awaits a refetch of this list,
// and the refetched list no longer holds the offer, so the offer's card
// UNMOUNTS before the mutation settles. A navigate() in a per-call onSuccess
// inside that card was skipped: the accept succeeded and the user stayed put.
// The second GET below really drops the offer, so that design fails here.
it("Accept opens the profile, though the refetch removes the offer's card", async () => {
  const get = vi.spyOn(clientMod.api, "GET");
  get.mockResolvedValueOnce({
    data: { profiles: [], incoming_offers: [INCOMING] },
    error: undefined,
  } as never);
  get.mockResolvedValue({
    data: {
      profiles: [
        {
          id: 5,
          name: "Pathology AI",
          kind: "individual",
          level: null,
          areas_count: 0,
          budget_currency: null,
          description: "",
          is_owner: true,
          can_edit: true,
        },
      ],
      incoming_offers: [],
    },
    error: undefined,
  } as never);
  const post = vi.spyOn(clientMod.api, "POST").mockResolvedValue({
    data: { profile_id: 5, outgoing_lost_read: true, owner: { user_id: 2, name: "Me", email: "me@umu.se" } },
    error: undefined,
  } as never);
  renderListWithRoutes();
  await userEvent.click(await screen.findByRole("button", { name: "Accept" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith("/api/profile-offers/{offer_id}/accept", {
      params: { path: { offer_id: 11 } },
    }),
  );
  await waitFor(() => expect(screen.getByTestId("loc")).toHaveTextContent("/profiles/5"));
  // The list really was refetched (the card really went away) before the page moved.
  expect(get.mock.calls.length).toBeGreaterThanOrEqual(2);
});

it("Decline answers the offer and stays on the page", async () => {
  vi.spyOn(clientMod.api, "GET").mockResolvedValue({
    data: { profiles: [], incoming_offers: [INCOMING] },
    error: undefined,
  } as never);
  const post = vi
    .spyOn(clientMod.api, "POST")
    .mockResolvedValue({ data: { id: 11, status: "declined" }, error: undefined } as never);
  renderListWithRoutes();
  await userEvent.click(await screen.findByRole("button", { name: "Decline" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith("/api/profile-offers/{offer_id}/decline", {
      params: { path: { offer_id: 11 } },
    }),
  );
  expect(screen.getByTestId("loc")).toHaveTextContent(/^\/profiles$/);
});

it("shows the server's reason on the refused offer's card, and stays on the page", async () => {
  vi.spyOn(clientMod.api, "GET").mockResolvedValue({
    data: { profiles: [], incoming_offers: [INCOMING] },
    error: undefined,
  } as never);
  vi.spyOn(clientMod.api, "POST").mockResolvedValue({
    data: undefined,
    error: {
      error: {
        code: "conflict",
        message: "You already own a profile with this name. Rename yours, then accept.",
      },
    },
    response: { status: 409, ok: false },
  } as never);
  renderListWithRoutes();
  await userEvent.click(await screen.findByRole("button", { name: "Accept" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/rename yours, then accept/i);
  expect(screen.getByTestId("loc")).toHaveTextContent(/^\/profiles$/);
});
