import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import * as clientMod from "../api/client";
import { theme } from "../theme/theme";
import { ProfileFundersCard } from "./ProfileFundersCard";

afterEach(() => {
  vi.restoreAllMocks();
});

const ONE = "/api/profiles/{profile_id}/funders/{slug}";
const EU = { slug: "eu_portal", name: "EU Funding & Tenders Portal", open_calls: 442, included: true };
const VINNOVA = { slug: "vinnova", name: "Vinnova", open_calls: 1, included: true };

function renderCard(getResult: unknown, putResult?: unknown) {
  vi.spyOn(clientMod.api, "GET").mockResolvedValue(getResult as never);
  const put = vi
    .spyOn(clientMod.api, "PUT")
    .mockResolvedValue(
      (putResult ?? { data: { funders: [EU, { ...VINNOVA, included: false }] }, error: undefined }) as never,
    );
  const qc = new QueryClient();
  render(
    <MantineProvider theme={theme} defaultColorScheme="dark">
      <QueryClientProvider client={qc}>
        <ProfileFundersCard profileId={5} />
      </QueryClientProvider>
    </MantineProvider>,
  );
  return { put, qc };
}

it("lists every funder with its open calls, switched on", async () => {
  renderCard({ data: { funders: [EU, VINNOVA] }, error: undefined });
  expect(screen.getByText(/loading funders/i)).toBeInTheDocument();
  const eu = await screen.findByRole("checkbox", { name: /EU Funding & Tenders Portal \(442 open calls\)/ });
  expect(eu).toBeChecked();
  expect(screen.getByRole("checkbox", { name: /Vinnova \(1 open call\)/ })).toBeChecked();
});

it("switching one off sends only that funder", async () => {
  const { put } = renderCard({ data: { funders: [EU, VINNOVA] }, error: undefined });
  await userEvent.click(await screen.findByRole("checkbox", { name: /Vinnova/ }));
  await waitFor(() =>
    expect(put).toHaveBeenCalledWith(ONE, {
      params: { path: { profile_id: 5, slug: "vinnova" } },
      body: { included: false },
    }),
  );
  await waitFor(() => expect(screen.getByRole("checkbox", { name: /Vinnova/ })).not.toBeChecked());
});

it("switching one back on sends only that funder", async () => {
  const { put } = renderCard(
    { data: { funders: [{ ...EU, included: false }, { ...VINNOVA, included: false }] }, error: undefined },
    { data: { funders: [{ ...EU, included: false }, VINNOVA] }, error: undefined },
  );
  await userEvent.click(await screen.findByRole("checkbox", { name: /Vinnova/ }));
  await waitFor(() =>
    expect(put).toHaveBeenCalledWith(ONE, {
      params: { path: { profile_id: 5, slug: "vinnova" } },
      body: { included: true },
    }),
  );
});

it("a saved switch refreshes this profile's inbox counts and no other profile's", async () => {
  const { qc } = renderCard({ data: { funders: [EU, VINNOVA] }, error: undefined });
  qc.setQueryData(["decision-counts", 5, {}], { inbox: 3 });
  qc.setQueryData(["decision-counts", 6, {}], { inbox: 3 });
  await userEvent.click(await screen.findByRole("checkbox", { name: /Vinnova/ }));
  await waitFor(() => expect(qc.getQueryState(["decision-counts", 5, {}])?.isInvalidated).toBe(true));
  expect(qc.getQueryState(["decision-counts", 6, {}])?.isInvalidated).toBe(false);
});

it("says so when the funders cannot be loaded", async () => {
  renderCard({ error: { error: { code: "server_error", message: "boom" } } });
  expect(await screen.findByRole("alert")).toHaveTextContent(/couldn't load the funders/i);
});

it("shows the server's refusal when a change is not saved", async () => {
  renderCard(
    { data: { funders: [EU, VINNOVA] }, error: undefined },
    { error: { error: { code: "not_found", message: "unknown funder" } } },
  );
  await userEvent.click(await screen.findByRole("checkbox", { name: /Vinnova/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("unknown funder");
});
