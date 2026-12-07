import { Button, Card, Group, Text } from "@mantine/core";

import type { IncomingOffer } from "../api/profiles";

/** One open offer addressed to the caller, on their Profiles page.
 *
 *  It only SHOWS the offer and reports clicks. ProfilesList owns Accept,
 *  Decline and the navigation after an accept, because this card does not
 *  survive an accept: the accept hook awaits a refetch of the list, the
 *  refetched list no longer holds this offer, and TanStack Query skips a
 *  per-call onSuccess whose component has unmounted (outside review
 *  2026-12-07). A refused Accept shows the server's own sentence: the only
 *  refusal a recipient can fix is a name clash with one of their own
 *  profiles, which they fix by renaming theirs. */
export function IncomingOfferCard({
  offer,
  busy,
  acceptError,
  declineFailed,
  onAccept,
  onDecline,
}: {
  offer: IncomingOffer;
  busy: boolean;
  acceptError: string | null;
  declineFailed: boolean;
  onAccept: () => void;
  onDecline: () => void;
}) {
  return (
    <Card withBorder radius="md" p="md" bg="var(--app-sidebar)">
      <Text size="sm">
        {`${offer.from_name} wants to hand you the profile “${offer.profile_name}”. If you accept, you become its owner.`}
      </Text>
      <Group gap="sm" mt="sm">
        <Button size="xs" disabled={busy} onClick={onAccept}>
          Accept
        </Button>
        <Button size="xs" variant="default" disabled={busy} onClick={onDecline}>
          Decline
        </Button>
      </Group>
      {acceptError && (
        <Text role="alert" c="red" size="sm" mt="xs">
          {acceptError}
        </Text>
      )}
      {declineFailed && (
        <Text role="alert" c="red" size="sm" mt="xs">
          Couldn't decline this offer. Reload the page and try again.
        </Text>
      )}
    </Card>
  );
}
