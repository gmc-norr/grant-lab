import { Button, Card, Checkbox, Group, Stack, Text, TextInput, Title } from "@mantine/core";
import { useState } from "react";

import { ApiError } from "../api/client";
import { useOfferProfile, useWithdrawProfileOffer, type ProfileOffer } from "../api/profiles";

function lastOfferLine(o: ProfileOffer): string {
  if (o.status === "declined") return `${o.to_email} declined your offer.`;
  if (o.status === "withdrawn") return `Your offer to ${o.to_email} was withdrawn.`;
  return `${o.to_email} accepted your offer.`;
}

/** Hand this profile to someone else, as an OFFER they accept. Mounted only
 *  when the profile-detail payload says `can_edit` (owner or admin).
 *
 *  `outgoingLostRead` and `offer` are PROPS, read off `GET /api/profiles/{id}`
 *  by ProfileDetail, never a second fetch this card owns (D17: the warning
 *  must land BEFORE the act). `outgoingLostRead` already answers "would THIS
 *  caller lose read" (false for an admin), so render it as given; never
 *  re-derive "is owner" from `can_edit`, which is also true for an admin.
 *
 *  Nothing about the profile changes when an offer is sent: no navigation,
 *  and the caller stays the owner until the recipient accepts. */
export function ProfileHandoverCard({
  profileId,
  outgoingLostRead,
  offer,
}: {
  profileId: number;
  outgoingLostRead: boolean;
  offer: ProfileOffer | null;
}) {
  const send = useOfferProfile(profileId);
  const withdraw = useWithdrawProfileOffer(profileId);
  const [email, setEmail] = useState("");
  const [keepReadAccess, setKeepReadAccess] = useState(false);

  if (offer?.status === "open") {
    return (
      <Card withBorder radius="md" p="md" bg="var(--app-sidebar)" mb="md">
        <Title order={2} size="h5" mb="sm">
          Hand over this profile
        </Title>
        <Text size="sm">
          Offered to {offer.to_email}. Nothing changes until they accept: the profile stays yours.
        </Text>
        <Group gap="sm" align="center" mt="sm">
          <Button variant="default" disabled={withdraw.isPending} onClick={() => withdraw.mutate(offer.id)}>
            Withdraw offer
          </Button>
          {withdraw.isError && (
            <Text role="alert" c="red" size="sm">
              Couldn't withdraw the offer. Reload the page and try again.
            </Text>
          )}
        </Group>
      </Card>
    );
  }

  const alreadyOpen = send.error instanceof ApiError && send.error.status === 409;
  return (
    <Card withBorder radius="md" p="md" bg="var(--app-sidebar)" mb="md">
      <Title order={2} size="h5" mb="sm">
        Hand over this profile
      </Title>
      <Text size="sm" mb="sm">
        The person you name gets an offer. The profile stays yours until they accept.
      </Text>
      {offer && (
        <Text size="sm" c="dimmed" mb="sm">
          {lastOfferLine(offer)}
        </Text>
      )}
      {outgoingLostRead && (
        <Text role="alert" size="sm" c="red" mb="sm">
          If they accept, you will lose access to this profile, unless you keep read access below.
        </Text>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          send.mutate(
            { email: email.trim(), keep_read_access: keepReadAccess },
            { onSuccess: () => setEmail("") },
          );
        }}
      >
        <Stack gap="sm">
          <TextInput
            label="New owner's email"
            placeholder="colleague@umu.se"
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.currentTarget.value)}
          />
          <Checkbox
            // The server writes the viewer row for the CURRENT owner, which is
            // not the caller when an admin offers someone else's profile.
            label="Keep the current owner's read access to this profile"
            checked={keepReadAccess}
            onChange={(e) => setKeepReadAccess(e.currentTarget.checked)}
          />
          <Group gap="sm" align="center">
            <Button type="submit" disabled={send.isPending || !email.trim()}>
              Send offer
            </Button>
            {send.isError && (
              // ONE generic message for an unknown, inactive or current-owner
              // address alike: the server sends one generic 400 for all three,
              // and this must not invent a more specific one.
              <Text role="alert" c="red" size="sm">
                {alreadyOpen
                  ? "This profile already has an open offer."
                  : "Couldn't offer this profile. Check the email address and try again."}
              </Text>
            )}
          </Group>
        </Stack>
      </form>
    </Card>
  );
}
