import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  Anchor,
  Button,
  Checkbox,
  Code,
  Group,
  PasswordInput,
  Paper,
  Stack,
  Text,
  TextInput,
  Title,
} from "@mantine/core";

import type { AccountSettings, ApiKeySummary } from "../api/account";
import { apiErrorMessage } from "../api/client";
import {
  useAccountSettings,
  useChangePassword,
  useDeleteApiKey,
  useSaveApiKey,
  useSaveSubscriptions,
  useUpdateName,
} from "../api/account";

export function Settings() {
  const { data, isLoading, isError } = useAccountSettings();
  if (isLoading) return <Text p="md">Loading…</Text>;
  if (isError || !data)
    return (
      <Text p="md" c="red" role="alert">
        Couldn't load settings.
      </Text>
    );
  return <SettingsForm data={data} />;
}

function SettingsForm({ data }: { data: AccountSettings }) {
  return (
    <Stack component="main" maw="40rem" mx="auto" px="xs" pt="md" pb="xl" gap="lg">
      <div>
        <Title order={1}>Settings</Title>
        <Text c="dimmed" size="sm">
          Signed in as <Code>{data.email}</Code>
          {data.is_admin && (
            <>
              {" · "}
              <Text span c="dimmed">
                admin
              </Text>
            </>
          )}
          .
        </Text>
      </div>
      <NameSection initial={data.name ?? ""} />
      <ApiKeySection summary={data.api_key ?? null} storageEnabled={data.api_key_storage_enabled} />
      {data.google_oidc_enabled && <GoogleSection linked={data.google_linked} />}
      {data.has_password && <PasswordSection />}
      <SubscriptionsSection profiles={data.profiles} emailEnabled={data.digest_email_enabled} />
    </Stack>
  );
}

function SectionCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Paper component="section" withBorder radius="md" p="md" bg="var(--app-sidebar)">
      <Title order={2} size="h4" mb="sm">
        {title}
      </Title>
      {children}
    </Paper>
  );
}

function NameSection({ initial }: { initial: string }) {
  const [name, setName] = useState(initial);
  const update = useUpdateName();
  return (
    <SectionCard title="Display name">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          update.mutate(name);
        }}
      >
        <Stack gap="sm">
          <TextInput
            label="How should we address you?"
            type="text"
            value={name}
            maxLength={200}
            placeholder="e.g. Pär Larsson"
            onChange={(e) => setName(e.currentTarget.value)}
          />
          <Group gap="sm" align="center">
            <Button type="submit" disabled={update.isPending}>
              Save name
            </Button>
            {update.isSuccess && (
              <Text role="status" c="teal" size="sm">
                Saved.
              </Text>
            )}
            {update.isError && <Text role="alert" c="red" size="sm">{apiErrorMessage(update.error, "Couldn't save your name. Please try again.")}</Text>}
          </Group>
        </Stack>
      </form>
    </SectionCard>
  );
}

function GoogleSection({ linked }: { linked: boolean }) {
  return (
    <SectionCard title="Google sign-in">
      {linked ? (
        <Text>
          Google sign-in:{" "}
          <Text span fw={700}>
            connected
          </Text>
          .
        </Text>
      ) : (
        // Native server-side OAuth start — full-page POST, not /api. Owned by the auth slice.
        <form method="post" action="/auth/google/start">
          <input type="hidden" name="link" value="1" />
          <Button type="submit">Connect Google account</Button>
        </form>
      )}
    </SectionCard>
  );
}

function PasswordSection() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const change = useChangePassword();
  return (
    <SectionCard title="Change password">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          change.mutate(
            { current_password: current, new_password: next },
            {
              onSuccess: () => {
                setCurrent("");
                setNext("");
              },
            },
          );
        }}
      >
        <Stack gap="sm">
          <PasswordInput
            label="Current password"
            autoComplete="current-password"
            required
            value={current}
            onChange={(e) => setCurrent(e.currentTarget.value)}
          />
          <PasswordInput
            label="New password"
            autoComplete="new-password"
            required
            value={next}
            onChange={(e) => setNext(e.currentTarget.value)}
          />
          <Group gap="sm" align="center">
            <Button type="submit" disabled={change.isPending}>
              Change password
            </Button>
            {change.isSuccess && (
              <Text role="status" c="teal" size="sm">
                Password changed.
              </Text>
            )}
            {change.isError && (
              <Text role="alert" c="red" size="sm">
                {(change.error as Error | null)?.message ?? "Couldn't change password."}
              </Text>
            )}
          </Group>
        </Stack>
      </form>
    </SectionCard>
  );
}

function SubscriptionsSection({
  profiles,
  emailEnabled,
}: {
  profiles: AccountSettings["profiles"];
  /** False on an install with no email transport (or DIGEST_DRY_RUN): nothing
   *  is sent, so the page must not promise a Monday email (UX review
   *  2026-10-31). The choices are still saved for when it is switched on. */
  emailEnabled: boolean;
}) {
  const [checked, setChecked] = useState<Set<number>>(
    () => new Set(profiles.filter((p) => p.subscribed).map((p) => p.id)),
  );
  const save = useSaveSubscriptions();
  if (profiles.length === 0) {
    return (
      <SectionCard title="Weekly digest subscriptions">
        <Text c="dimmed" size="sm">
          No profiles to subscribe to yet —{" "}
          <Anchor component={Link} to="/profiles/new">
            create one
          </Anchor>
          .
        </Text>
      </SectionCard>
    );
  }
  return (
    <SectionCard title="Weekly digest subscriptions">
      {emailEnabled ? (
        <Text c="dimmed" size="sm" mb="sm">
          Check the profiles whose Monday-morning digest you want emailed to you.
        </Text>
      ) : (
        <Text c="dimmed" size="sm" mb="sm" data-field="digest-email-off">
          Email delivery is not yet enabled. Your subscriptions are saved, and the weekly digest
          will be sent once an administrator enables email.
        </Text>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate([...checked], {
            // Reconcile from the server's authoritative response so any profiles
            // that were deactivated between load and save are immediately reflected
            // (rather than leaving the checkbox state diverged from server reality).
            onSuccess: (res) => setChecked(new Set(res.subscribed)),
          });
        }}
      >
        <Stack gap="sm">
          <Stack gap="xs">
            {profiles.map((p) => (
              <Checkbox
                key={p.id}
                label={p.name}
                checked={checked.has(p.id)}
                onChange={(e) =>
                  {
                  const isChecked = e.currentTarget.checked;
                  setChecked((prev) => {
                    const nextSet = new Set(prev);
                    if (isChecked) nextSet.add(p.id);
                    else nextSet.delete(p.id);
                    return nextSet;
                  });
                  }
                }
              />
            ))}
          </Stack>
          <Group gap="sm" align="center">
            <Button type="submit" disabled={save.isPending}>
              Save subscriptions
            </Button>
            {save.isSuccess && (
              <Text role="status" c="teal" size="sm">
                Saved.
              </Text>
            )}
            {save.isError && <Text role="alert" c="red" size="sm">{apiErrorMessage(save.error, "Couldn't save subscriptions. Please try again.")}</Text>}
          </Group>
        </Stack>
      </form>
    </SectionCard>
  );
}

const KEY_STATUS_LABEL: Record<string, string> = {
  working: "working",
  rejected: "not accepted by Anthropic",
  out_of_credit: "out of credit",
  spend_limit: "spend limit reached",
};

function ApiKeySection({
  summary,
  storageEnabled,
}: {
  summary: ApiKeySummary | null;
  storageEnabled: boolean;
}) {
  const [value, setValue] = useState("");
  const [replacing, setReplacing] = useState(false);
  const save = useSaveApiKey();
  const remove = useDeleteApiKey();
  // Saving and replacing need the master key; showing and deleting a saved
  // key do not, so they stay available when storage is switched off.
  const showForm = storageEnabled && (!summary || replacing);
  return (
    <SectionCard title="Anthropic API key">
      <Stack gap="sm">
        <Text size="sm">
          Soon, matching will run on your own Anthropic API key, so you pay for your own matching.
          Your key is not used yet: saving it now only checks it and stores it. After you save it,
          the key is stored encrypted and is never shown again, to anyone.
        </Text>
        <Text size="sm" c="dimmed">
          Tip: in the Anthropic Console, make a separate workspace for this app, set a monthly spend
          limit on that workspace, and create the key inside it. Spend limits apply to a workspace,
          not to a single key.
        </Text>
        {!storageEnabled && (
          <Text role="status">Saving keys isn't set up on this server yet. Ask an admin.</Text>
        )}
        {summary && (
          <Text>
            Saved key: <Code>sk-ant-…{summary.last4}</Code> ·{" "}
            {KEY_STATUS_LABEL[summary.status] ?? summary.status} · checked{" "}
            {new Date(summary.checked_at).toLocaleDateString()}
          </Text>
        )}
        {showForm && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void save.save(value).then((ok) => {
                if (ok) {
                  setValue("");
                  setReplacing(false);
                }
              });
            }}
          >
            <Stack gap="sm">
              <PasswordInput
                label={summary ? "Your new key" : "Your key"}
                placeholder="sk-ant-…"
                autoComplete="off"
                value={value}
                onChange={(e) => setValue(e.currentTarget.value)}
              />
              <Group gap="sm">
                <Button type="submit" disabled={save.isPending || value.trim() === ""}>
                  {save.isPending ? "Checking…" : "Check and save key"}
                </Button>
                {summary && (
                  <Button
                    variant="default"
                    onClick={() => {
                      save.reset();
                      setReplacing(false);
                      setValue("");
                    }}
                  >
                    Cancel
                  </Button>
                )}
              </Group>
            </Stack>
          </form>
        )}
        {summary && !showForm && (
          <Group gap="sm">
            {storageEnabled && (
              <Button
                variant="default"
                onClick={() => {
                  save.reset();
                  setReplacing(true);
                }}
              >
                Replace key
              </Button>
            )}
            <Button
              color="red"
              variant="light"
              disabled={remove.isPending}
              onClick={() => {
                if (window.confirm("Delete your saved Anthropic key?")) remove.mutate();
              }}
            >
              Delete key
            </Button>
          </Group>
        )}
        {save.error != null && (
          <Text role="alert" c="red" size="sm">
            {apiErrorMessage(save.error, "Couldn't save the key. Please try again.")}
          </Text>
        )}
        {remove.isError && (
          <Text role="alert" c="red" size="sm">
            {apiErrorMessage(remove.error, "Couldn't delete the key. Please try again.")}
          </Text>
        )}
      </Stack>
    </SectionCard>
  );
}
