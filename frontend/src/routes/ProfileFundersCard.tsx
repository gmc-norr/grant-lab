import { Card, Checkbox, Stack, Text, Title } from "@mantine/core";

import { apiErrorMessage } from "../api/client";
import { useProfileFunders, useSetProfileFunder } from "../api/profiles";

function openCalls(n: number) {
  return `${n} open call${n === 1 ? "" : "s"}`;
}

/** "Funders to match" — the owner's funder switches for one profile.
 *
 *  Mounted only when the detail payload says `can_edit`, like the sharing card;
 *  the endpoints behind it answer 403 to anyone else. Each click sends ONE
 *  funder and its new state, so two tabs cannot undo each other's switches. */
export function ProfileFundersCard({ profileId }: { profileId: number }) {
  const funders = useProfileFunders(profileId);
  const setFunder = useSetProfileFunder(profileId);
  const rows = funders.data?.funders ?? [];

  return (
    <Card withBorder radius="md" p="md" bg="var(--app-sidebar)" mb="md">
      <Title order={2} size="h5" mb="sm">
        Funders to match
      </Title>
      <Text size="sm" c="dimmed" mb="sm">
        Calls from a funder you switch off are not rated for this profile and do not show in its
        calls list. New funders are switched on automatically.
      </Text>
      {funders.isError ? (
        <Text size="sm" c="red" role="alert">
          Couldn't load the funders.
        </Text>
      ) : funders.isPending ? (
        <Text size="sm">Loading funders…</Text>
      ) : (
        <Stack gap="xs">
          {rows.map((f) => (
            <Checkbox
              key={f.slug}
              label={`${f.name} (${openCalls(f.open_calls)})`}
              checked={f.included}
              disabled={setFunder.isPending}
              onChange={(e) => setFunder.mutate({ slug: f.slug, included: e.currentTarget.checked })}
            />
          ))}
        </Stack>
      )}
      {setFunder.isError && (
        <Text size="sm" c="red" role="alert" mt="xs">
          {apiErrorMessage(setFunder.error, "Couldn't save the funders. Please try again.")}
        </Text>
      )}
    </Card>
  );
}
