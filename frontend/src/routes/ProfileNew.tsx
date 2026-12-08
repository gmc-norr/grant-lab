import { Anchor, Box, Button, Group, NativeSelect, Radio, Stack, Text, Textarea, TextInput, Title } from "@mantine/core";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { useCreateProfile, type ProfileCreateBody } from "../api/profiles";
import { StructuredFields, type StructuredValues } from "./StructuredFields";
import { ProfileOptions } from "./ProfileOptions";

const EMPTY_STRUCT: StructuredValues = {
  areas: "", career_stage: "", applicant_types: "", role: "", years_since_phd: "",
  org_type: "", capabilities: "", patient_populations: "", scale: "",
  funding_instruments: "", funder_exclusions: "", country: "", host_institution: "",
};

export function ProfileNew() {
  const navigate = useNavigate();
  const create = useCreateProfile();
  const [name, setName] = useState("");
  const [kind, setKind] = useState("organizational_unit");
  const [missionText, setMissionText] = useState("");
  const [orcids, setOrcids] = useState("");
  const [namesAffiliations, setNamesAffiliations] = useState("");
  const [pastedGrants, setPastedGrants] = useState("");
  const [struct, setStruct] = useState<StructuredValues>(EMPTY_STRUCT);
  const [fill, setFill] = useState<"draft" | "by_hand">("draft");
  const setS = (k: keyof StructuredValues, v: string) => setStruct((p) => ({ ...p, [k]: v }));

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const byHand = fill === "by_hand";
    const body: ProfileCreateBody = {
      name, kind, level: "", fill,
      // Only drafting reads these; the server refuses them on a by-hand create.
      orcids: byHand ? "" : orcids,
      names_affiliations: byHand ? "" : namesAffiliations,
      pasted_grants: byHand ? "" : pastedGrants,
      mission_text: missionText, ...struct,
    };
    create.mutate(body, { onSuccess: (out) => navigate(`/profiles/${out.id}/edit`) });
  }

  return (
    <Box component="main" maw="44rem" mx="auto" px="xs" pt="md" pb="xl">
      <Anchor component={Link} to="/profiles" size="sm">
        ← All profiles
      </Anchor>
      <Title order={1} mt="xs">Create a profile</Title>
      <Text c="dimmed" size="sm" mb="md">
        Your research interests and funding preferences
      </Text>
      <form onSubmit={submit}>
        <Stack gap="sm">
          <TextInput label="Profile name" required maxLength={200} value={name}
                     placeholder="e.g. Digital Pathology Lab" onChange={(e) => setName(e.currentTarget.value)} />
          <NativeSelect
            label="Profile type"
            data={[
              { value: "organizational_unit", label: "Research group" },
              { value: "individual", label: "Individual researcher" },
            ]}
            value={kind}
            onChange={(e) => setKind(e.currentTarget.value)}
          />
          <Radio.Group
            label="How should the profile be filled in?"
            value={fill}
            onChange={(v) => setFill(v === "by_hand" ? "by_hand" : "draft")}
          >
            <Stack gap={4} mt={4}>
              <Radio value="draft" label="Draft it for me from my publications and text" />
              <Radio value="by_hand" label="I'll fill it in myself" />
            </Stack>
          </Radio.Group>
          <Textarea label="What do you research?" rows={4}
                    description={fill === "by_hand"
                      ? "This becomes the profile's description. You can edit it after."
                      : "Used, with your publications, to draft the description."}
                    value={missionText} onChange={(e) => setMissionText(e.currentTarget.value)} />
          <Textarea label="Research areas" description="Optional keywords, one per line — e.g. digital pathology" rows={2} value={struct.areas} onChange={event => setS("areas", event.currentTarget.value)} />
          {/* The three facts that decide eligibility are asked up front; folded,
              they were skipped and no call could be checked for eligibility
              (UX review 2026-10-31). Everything else stays optional and folded. */}
          <StructuredFields kind={kind} values={struct} onChange={setS} part="eligibility" />
          <ProfileOptions title="Additional preferences (optional)">
            <StructuredFields kind={kind} values={struct} onChange={setS} hideAreas part="rest" />
          </ProfileOptions>
          {fill === "draft" && (
          <ProfileOptions title="Publications and previous grants">
          <Textarea label="Member ORCIDs" description="(one per line; for an individual, your own)" rows={2}
                    value={orcids} placeholder="0000-0001-2345-6789" onChange={(e) => setOrcids(e.currentTarget.value)} />
          <Textarea label="Members by name" description="(one per line: Last F | Affiliation)" rows={2}
                    value={namesAffiliations} onChange={(e) => setNamesAffiliations(e.currentTarget.value)} />
          <Textarea label="Pasted past grants" description="(optional, titles + abstracts)" rows={4}
                    value={pastedGrants} onChange={(e) => setPastedGrants(e.currentTarget.value)} />
          </ProfileOptions>
          )}
          <Group gap="sm" align="center">
            <Button type="submit" disabled={create.isPending}>Create profile</Button>
            {create.isError && (
              <Text role="alert" c="red" size="sm">
                {(create.error as Error | null)?.message ?? "Couldn't create the profile."}
              </Text>
            )}
          </Group>
        </Stack>
      </form>
    </Box>
  );
}
