# Per-user Anthropic keys and hosted-only ranking — design

Date: 2026-12-03. Status: agreed in brainstorming with the user, step by step; revised the same day after a
design and source review (revision 2, see "Changes in revision 2" at the end). Not built.

## The job

grant-lab rates every (profile, call) pair and shows each profile's calls as a ranked list. Today a local
model (Gemma 4 E4B via Ollama, on this machine's GPU) rates every pair, and Sonnet re-checks the pairs that
score high, on one app-wide Anthropic key. The app is moving to Azure with no GPU.

From now on:

- **Each user pays for their own matching.** Every user must add their own Anthropic API key.
- **Ranking is hosted only.** Haiku rates every pair; Sonnet re-checks the high scorers. No local model at
  all: no Gemma, no embedding model, no Ollama.
- **The profile's current owner pays.** People a profile is shared with see results and pay nothing.
- **Ownership is never pushed onto someone.** Handing a profile over is an *offer*; ownership (and the bill)
  moves only when the recipient accepts. Sharing for viewing is unchanged and needs no acceptance.
- **A broken key pauses matching; it never fails silently and never falls back to someone else's key.**
- **The owner chooses which funders (sources) a profile is matched against.** New funders are on by default.

Not in scope: the Azure move itself; a hosted topic pre-filter (added later only if bills grow); Jev or other
typed-answer models (decided against: they charge per pair like Haiku, add a second US-hosted vendor, and can
drop the broad calls the user wants); per-viewer billing; email alerts (email is in dry-run on the live app).

## Why these choices (evidence)

- Haiku cost, measured 2026-12-02 on 60 real replies with this app's prompt: about **$0.001 a rating** at list
  price ($0.10 in / $0.50 out per million tokens for `claude-haiku-5-5`, claude-api skill `shared/models.md`).
  Not from a bill.
- Volume, measured during the ranking-freshness work: about 10–40 new or changed pairs a day per profile. A
  pair is rated once and again only when the call, the profile or the scoring setup changes.
- PREDICTED (not run): per owner about $0.30–1.30/month for Haiku plus about $5/month for the Sonnet
  re-check at today's escalation volume (~10/day × ~$0.018).
- PREDICTED (not run): first rating of 451 open calls for one profile ≈ $0.45 Haiku + Sonnet re-checks. If
  about 1 in 10 is re-checked (45 × ~$0.018 ≈ $0.81), the total is ≈ **$1.26**. The re-check share on a first
  pass has not been measured.
- Rating quality on 30 labelled calls (not blind): Haiku topic-AUC 0.972/0.993, Sonnet 0.955, Gemma 0.94–0.96.
  These cannot be told apart on 30 calls; a blind-labelled test is still owed and is not blocked by this work.

## Part 1 — Keys

**Storage (envelope encryption).**

- New table `user_api_keys`, one row per user: `user_id` (unique, FK users ON DELETE CASCADE), `provider`
  (`'anthropic'`), `version` (integer from one shared sequence: a new, bigger number on every save, never reused, even after a delete), `ciphertext`, `nonce`, `wrapped_data_key`,
  `kek_id` (which master key wrapped it), `last4`, `status` (`working` | `rejected` | `out_of_credit` |
  `spend_limit`), `status_detail`, `checked_at`, `created_at`, `updated_at`.
- Each key is encrypted with its own random 256-bit data key (AES-GCM, from `cryptography`, already a
  dependency). The data key is **wrapped by a master key inside Azure Key Vault**. The master key never
  leaves the vault: unwrapping is a vault operation, and every one is logged by Azure.
- On this machine (dev, tests, the current live box) a stand-in master key from `.env` does the vault's job,
  behind the same small interface (`wrap(data_key) -> bytes`, `unwrap(blob) -> data_key`). Tests use the
  stand-in only.

**Adding a key (Settings page, `frontend/src/routes/Settings.tsx`).**

1. The user pastes the key and presses Save.
2. The server checks it with `GET /v1/models`, which is free and proves the key is accepted (claude-api skill
   `shared/api-sign-in.md`). It does **not** prove the account has credit; the first real rating shows that.
3. If accepted, it is encrypted and saved. The page then shows only `sk-ant-…<last4>`, the status and when
   it was last checked.
4. Buttons: Replace, Delete. There is no way to read a key back, for anyone, admins included.
5. Setup advice on the page. Anthropic sets spend limits on a **workspace** (or the whole organization), not
   on a single key (platform.claude.com/docs/en/build-with-claude/workspaces). So: create a separate,
   non-default workspace for this app in the Anthropic Console, set a monthly spend limit on it, and make the
   key inside that workspace. (A limit on the Default workspace may not count all usage, per the same page.)
6. Before the first save the page states what saving starts, counted over **all profiles this user owns**
   and only their switched-on funders: "Saving starts rating 451 open calls across your 1 profile: about
   $0.45 for Haiku, plus about $0.81 if 1 in 10 needs a Sonnet re-check." The Sonnet part is shown separately
   and labelled an assumption.

**Using a key.** The drain job may hold an owner's unwrapped key in memory during one drain run, and never
longer. The key is never written to a log, an error message, an API response, `last_error`, `raw_response`,
or the browser after saving. Exceptions from the SDK are logged by type and status only.

**Pre-flight check before every paid request.** A drain claims a batch first and works through it, so
anything can change between two jobs. Before each paid request (Haiku, Sonnet or bootstrap), in a short
read, the worker checks:

- who pays now: the profile's current owner (or, for a bootstrap job, the payer stored on the job);
- that this payer's account is `active`;
- that the payer's key row still has the same `version` as the key held in memory, with status `working`;
- that the call's source is not switched off for this profile.

If the source is switched off, the job is dropped. If anything else changed, the in-memory key is thrown
away and the job goes back to `pending` with no attempt used. A key that was replaced is unwrapped fresh on
the next job.

**Errors land on the key that caused them.** A status change from an Anthropic error is written only where
`version` still equals the version that made the request (`UPDATE … WHERE user_id = :u AND version = :v`).
A late 401 from an old key can never mark its replacement `rejected`.

**What this protects, stated honestly to users.** A stolen database or backup reveals no keys. A full takeover
of the running server or container does: whoever controls the app can do what the app does. Limits on that
damage: each user's spend limit, users can revoke a key in Anthropic's console, an alert on unusual vault
unwrap volume, and a hardened server (updates, only HTTPS open, no password logins).

## Part 2 — How a rating runs

**Picking work.** `claim_pending_jobs` claims only jobs whose profile's current owner (`profiles.created_by`)
is `active` and has a key with status `working`. Jobs for other owners stay `pending`: not failed, no attempt
used. When the owner fixes the key, they are claimed on the next drain. That is the automatic catch-up. The
pre-flight check (Part 1) re-checks the same facts per job, because they can change after the claim.

**Rating one pair (`rank_pair`).**

1. The free rule gates, as today: timeline (closed), budget, TRL; `must_include` as today.
2. Haiku (`claude-haiku-5-5`) rates the pair with `enable_analysis=True` (topic, eligibility, exclusions,
   quotes, summary, things to check), on the owner's key.
3. If the outcome meets today's escalation rule (score ≥ `RANKING_ESCALATION_MIN_SCORE`, or eligibility
   `fail` with topic ≥ 3), Sonnet (`REMOTE_RANK_MODEL`) re-checks it on the owner's key and its result
   replaces Haiku's, as Sonnet replaces Gemma's today.
4. The embedding gate is removed.

**A Sonnet re-check that could not run never re-buys the Haiku rating.** Today, when the re-check is owed
but cannot run (daily cap, service failure), the local result is stored with `escalation_state = 'pending'`,
and the freshness rule (`ranking/freshness.py`, the `escalation_state IS DISTINCT FROM 'pending'` test)
makes the pair due again; the next pass re-runs all of `rank_pair`. With Gemma that was free; with Haiku it
is paid. New rule: when Haiku succeeded and Sonnet is owed, the Haiku result is stored with its three stamps
(profile, call and scoring fingerprints) and `escalation_state = 'pending'`. The next pass for that pair,
if all three stamps still match, runs **Sonnet only** on the stored Haiku result. If any stamp changed, the
pair is rated from scratch as normal. This covers a cap reset, a repaired key and a service outage alike.

**When Anthropic says no.** Codes from Anthropic's docs, read 2026-12-03:
platform.claude.com/docs/en/api/errors and platform.claude.com/docs/en/api/rate-limits.

| Response | Key status | Effect |
|---|---|---|
| 401 `authentication_error`, 403 `permission_error` | `rejected` | owner paused, job back to `pending`, no attempt used |
| 402 `billing_error` | `out_of_credit` | same |
| 400 `invalid_request_error` whose message starts with "You have reached your specified API usage limits" or "You have reached your specified workspace API usage limits" (a spend limit the user set) | `spend_limit` | same |
| 429 with `error.details.error_code == "enforced_spend_limit_reached"` (the account tier's monthly cap) | `spend_limit` | same |
| any other 400 | unchanged | a bug in our request: the job fails as a service failure (retried, never suppresses the pair), logged by type only |
| other 429, 500, 529, timeouts | unchanged | retried later as today (service failure) |
| reply unusable (refusal, cut off, bad JSON) | unchanged | as today's parse failure for that pair |

The user-set spend limit has **no documented machine-readable code**; the message start is the only
documented signal. So: the two prefixes live in one place in the code, the contract tests pin both the
400 and the 429 shape, and the first live check with a real key and a tiny workspace limit confirms the text.
How a miss would show: if Anthropic changed the wording, these 400s would fall to "any other 400", jobs would
fail as service failures and show as failed ratings in the admin view; nothing would be charged, because the
request was refused.

A paused owner's key is re-checked with the free `GET /v1/models` at most once an hour; a `working` answer
alone does not lift `out_of_credit`/`spend_limit` (it cannot see credit), so those lift when the owner
presses "Try again" on Settings or replaces the key, and the next real rating confirms.

**The spend ledger records who paid.** Every paid request (Haiku, Sonnet, bootstrap) writes one row with
`payer_user_id`, `profile_id`, `call_id` (if any), `model`, `stage` (`rate` | `recheck` | `bootstrap`),
outcome and token usage. This replaces today's `ranking_remote_attempts` rows, which have no payer
(`ranking/remote_attempts.py`). It ships with the first hosted-ranking slice, even though the cost line
comes later. Caps and costs are counted by `payer_user_id`, never by looking up the profile's owner now, so
a handover does not move the old owner's spending onto the new owner.

**Per-owner safety cap.** Today's app-wide `RANKING_REMOTE_DAILY_CAP` becomes a per-payer daily cap for
Sonnet, plus a new per-payer daily cap for Haiku. They exist to stop a bug in our code from running up a
user's bill; the user's own spend limit is the main guard. Hitting the cap leaves jobs pending until the next
day and shows on the owner's banner.

**Funder choice.** Each profile stores the sources it has switched **off** (`excluded_sources`, a list of
source keys). Anything not listed is on, so a new source is on for every profile automatically.

- **Every** path that queues jobs skips pairs whose call's source is excluded for that profile:
  `enqueue_for_pair`, `bulk_enqueue_for_calls`, `reconcile_missing_rankings`, and `backfill_profile`
  (`ranking/backfill.py`), which inserts jobs directly after a profile edit (`profiles/post_edit.py`), a
  finished bootstrap (`profiles/bootstrap_worker.py`) and the admin "Re-rank everything" button
  (`web/api/admin.py`).
- Switching a source off deletes that profile's `pending` jobs for it. A job already claimed is caught by the
  pre-flight check and dropped.
- The calls list hides calls from excluded sources for that profile (existing rankings are kept, not deleted).
- Switching a source back on queues its missing pairs through `reconcile_missing_rankings`.

**Freshness.** The scoring fingerprint (`ScoringConfig.fingerprint`, `ranking/freshness.py`) hashes
`local_model`; it becomes the rating model (Haiku), and the embedding thresholds and `logprobs_enabled` leave
it. That change makes every pair due once — wanted: that is the switch-over. Key status and key presence must
**not** be hashed (today's `remote_enabled` is deliberately not hashed; same rule), so a pause or a new key
never forces a re-rate.

## Part 3 — What people see

- **No key yet:** the user can sign in, look around, and **create a profile by hand**. That is a new, explicit
  path: the profile is created with no bootstrap job, so it is editable at once. (Today every create queues a
  bootstrap job — `create_profile_with_bootstrap` in `profiles/create.py` — and the edit form locks while it is
  queued — `drafting` in `frontend/src/routes/ProfileEdit.tsx`. A keyless user would get a profile they cannot
  edit.) "Draft from my publications and text" needs a working key; it uses Haiku, and the job stores the
  person who started it as its payer, so the creator pays even if the profile is handed over before the draft
  runs. Their profiles show: "Add your Anthropic key in Settings to start matching."
- **Owner whose key stopped working:** a banner on their profiles and calls list, e.g. "Your Anthropic key
  stopped working (out of credit) on 3 Dec. Matching is paused. 37 new calls are waiting. [Fix in Settings]".
  The count is the owner's pending jobs.
- **Viewer of a shared profile:** "Matching is paused: the owner's key isn't working." No reason given.
- **Old ratings** (Gemma, Sonnet) stay visible with their model label until the pair is re-rated.
- **Cost line per profile:** "This month: 412 ratings, about $0.52 (Haiku $0.41, Sonnet $0.11). Your real bill
  is in your Anthropic account." Computed from the ledger's token usage times the price list, for this payer;
  labelled an estimate.
- No email alerts in this design (email is in dry-run on the live app). The banner is the alert.

**Handing a profile over (offer, then accept).** Replaces today's one-step transfer
(`transfer_profile` in `web/api/profiles.py`), which moves ownership at once to any active user.

1. The owner (or an admin, for an owner who can no longer log in) offers the profile to an active user by
   email. The refusal for an unknown, inactive or ineligible recipient stays the one generic 400 it is today.
2. **Nothing changes yet.** The sender stays the owner and keeps paying. One open offer per profile; the
   sender or an admin can withdraw it.
3. The recipient sees the offer on their Profiles page: "Ana wants to hand you the profile 'Pathology AI'.
   If you accept, you own it and its matching is paid from your Anthropic key: about $X to rate its open
   calls, then about $Y a month." Buttons: Accept, Decline.
4. On Accept, ownership moves (the same one-transaction move as today). If the recipient has no working key,
   the page says matching will pause until they add one, and they can still accept. A rating already in
   flight finishes on the old owner's key and is recorded against them.
5. A name clash (the recipient already owns an active profile with that name) is checked at accept time and
   told to the recipient, who already knows their own profile names. The sender only ever sees "offered",
   "accepted", "declined" or "withdrawn".
6. If the old owner's account is disabled while an offer waits, the pre-flight check stops using their key,
   so matching pauses until someone accepts.

## Part 4 — What goes away

- Ollama is not used at all. Removed, not left dormant (it stays in git history):
  `ranking/ollama_client.py`, `ranking/validate_ev.py`, the logprobs path, `embeddings/` (client, cli,
  refresh), the embedding gate, the call and profile embedding columns' writers, the "Topic similarity" chip
  (`CriterionChips.tsx`, `MatchCallOverview.tsx`), the cosine sort tie-break (`web/api/calls.py`), and the
  golden-set cosine-disagreement miner (`candidates_cosine_disagreement` in `ranking/golden_set.py`, shown in
  `AdminGoldenSet.tsx`). Files that import Ollama or embeddings today (grep, 2026-12-03, 17 files):
  embeddings/{client,cli,refresh}.py, ingestion/{cli,orchestrator}.py, main.py, profiles/{bootstrap,
  bootstrap_worker,fingerprint,post_edit}.py, ranking/{anthropic_client,ollama_client,rank_pair,validate_ev,
  worker}.py, scheduler.py, web/api/profiles.py.
- Dropping the embedding columns from the database is a separate later migration, not part of this work.
- Profile bootstrap moves from Gemma to Haiku on the stored payer's key.
- The app-wide `ANTHROPIC_API_KEY` is no longer used for ranking. No shared fallback key.
- `docs/ARCHITECTURE.md` and the `CLAUDE.md` "LLM" section are updated in the commits that change them.

## Contract tests (all with a fake Anthropic transport; no real calls, no cost)

1. **No leak.** Save a key, run ratings that succeed and that fail with each error class above, then search
   every captured log record, API response body, job `last_error` and stored `raw_response` for the key
   string: zero hits. Proven to bite by a deliberate leak (log the key once) that must turn it red.
2. **The right person pays.** A pair is rated only with its profile's current owner's key. Two owners, two
   keys, the fake records which key each request carried.
3. **An offer moves nothing.** Offer a profile with pending jobs to a recipient who already has a working key:
   across several drains every request still carries the sender's key. After Accept, the next request carries
   the recipient's key. After Decline or Withdraw, nothing changed.
4. **Changes between two jobs in one drain.** Within one drain: replace the owner's key between job 1 and
   job 2 (job 2 uses the new key); disable the owner's account between job 1 and job 2 (job 2 is not sent and
   stays `pending` with unchanged `attempts`); a 401 that arrives for the old key version does not mark the
   new version `rejected`.
5. **A pause pauses.** For each pausing response — 401, 403, 402, the spend-limit 400 (both message
   prefixes) and the spend-cap 429 — the owner's jobs stay `pending` with unchanged `attempts` across several
   drains, and other owners' jobs are rated. Fixing the key rates all waiting jobs. Proven to bite: an
   unrelated 400 must **not** pause the owner.
6. **Haiku is bought once.** Haiku succeeds and Sonnet is owed but blocked (a) by the per-payer cap, then the
   cap resets, and (b) by a 402, then the key is fixed. With unchanged inputs, each case makes exactly one
   Haiku request and one Sonnet request across both drains. Changing the profile in between makes a fresh
   Haiku request.
7. **Funder choice.** An excluded source queues nothing for that profile through every queueing path,
   including `backfill_profile` after a profile edit; its calls are hidden. Excluding a source after its jobs
   were queued sends none of them. Switching it back on queues exactly the missing pairs. A newly added source
   is on for an existing profile.
8. **Spending stays with the payer.** The old owner incurs charges, then hands the profile over the same day:
   the old owner's cap count and cost keep those charges; the new owner's start at zero.
9. **Caps hold per payer.** One payer at the cap does not stop another payer's ratings.
10. **Keyless profile creation.** A user with no key creates a profile by hand: no bootstrap job exists and
    the profile is editable at once.
11. **Write-only.** No API route returns more of a key than `last4`; checked over the whole route table, not a
    hand-picked list.
12. **Freshness.** Adding, breaking or fixing a key does not change any fingerprint; switching the rating model
    does.

## Build order (each slice works and ships on its own)

1. Keys: table, envelope encryption with the stand-in master key, Settings page (save, check, replace,
   delete, workspace advice). Nothing uses the keys yet.
2. Funder choice per profile, on every queueing path. Ships **before** paid rating, so owners can cut the
   first run's cost before it happens.
3. Profile handover as offer-and-accept, and the keyless "create by hand" path.
4. Rating on the owner's key: Haiku rates, Sonnet re-checks (Sonnet-only retry), pre-flight check, pause and
   banners, the payer ledger, per-payer caps, the first-save estimate, the fingerprint change.
5. Remove Ollama and embeddings; bootstrap on Haiku with a stored payer.
6. Cost line.

Azure Key Vault replaces the stand-in master key as part of the Azure move. Nothing is deployed without the
user's word.

## Open, to settle in the plan

- The exact per-payer cap values (today's app-wide Sonnet cap is `RANKING_REMOTE_DAILY_CAP`).
- Confirm the spend-limit 400 message text once with a real key in a workspace with a tiny limit (a cent or
  two of real spend; ask the user first).
- Haiku `effort`: the 2026-12-02 trial used the app's `REMOTE_RANK_EFFORT` ("high"); keep unless measured
  otherwise.

## Changes in revision 2 (2026-12-03)

From a design and source review, each point checked against the code and Anthropic's docs before changing:

- Handover is an offer the recipient accepts (the user's choice); before, the recipient's key started paying
  at once without their consent.
- Spend limits the user sets return **400** `invalid_request_error`, not 429; added to the pause table. Users
  are told to set the limit on a dedicated workspace, since limits are per workspace, not per key.
- A per-job pre-flight check and a key `version`, because a drain claims a batch and the payer, key or account
  can change between jobs.
- Sonnet-only retry, because the old "re-run the whole pair" retry would buy Haiku again.
- `backfill_profile` added to the funder filter; switching a source off drops its queued jobs.
- The spend ledger records the payer from the first paid release.
- The first-save estimate counts all owned profiles and shows the Sonnet part separately; funder choice now
  ships before paid rating.
- An explicit keyless "create by hand" path, and a stored payer on bootstrap jobs.
