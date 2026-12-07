import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import type { IncomingOffer } from "../api/profiles";
import { renderWithProviders } from "../test-utils";
import { IncomingOfferCard } from "./IncomingOfferCard";

afterEach(() => {
  vi.restoreAllMocks();
});

const OFFER: IncomingOffer = {
  id: 11,
  profile_id: 5,
  profile_name: "Pathology AI",
  from_name: "Ana",
  created_at: "2026-12-07T10:00:00Z",
};

function renderOffer(props: { busy?: boolean; acceptError?: string | null } = {}) {
  const onAccept = vi.fn();
  const onDecline = vi.fn();
  renderWithProviders(
    <IncomingOfferCard
      offer={OFFER}
      busy={props.busy ?? false}
      acceptError={props.acceptError ?? null}
      declineFailed={false}
      onAccept={onAccept}
      onDecline={onDecline}
    />,
  );
  return { onAccept, onDecline };
}

it("names the sender and the profile, and reports each click", async () => {
  const { onAccept, onDecline } = renderOffer();
  expect(screen.getByText(/Ana wants to hand you the profile “Pathology AI”/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Accept" }));
  await userEvent.click(screen.getByRole("button", { name: "Decline" }));
  expect(onAccept).toHaveBeenCalledTimes(1);
  expect(onDecline).toHaveBeenCalledTimes(1);
});

it("shows the refusal it is given, and disables both buttons while busy", () => {
  renderOffer({
    busy: true,
    acceptError: "You already own a profile with this name. Rename yours, then accept.",
  });
  expect(screen.getByRole("alert")).toHaveTextContent(/rename yours, then accept/i);
  expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Decline" })).toBeDisabled();
});
