# Per-user Anthropic keys and hosted-only ranking — design

Date: 2026-12-03. Status: agreed in brainstorming with the user, step by step; not built.

## The job

grant-lab rates every (profile, call) pair and shows each profile's calls as a ranked list. Today a local
model (Gemma 4 E4B via Ollama, on this machine's GPU) rates every pair, and Sonnet re-checks the pairs that
score high, on one app-wide Anthropic key. The app is moving to Azure with no GPU.

From now on:

- **Each user pays for their own matching.** Every user must add their own Anthropic API key.
- **Ranking is hosted only.** Haiku rates every pair; Sonnet re-checks the high scorers. No local model at
  all: no Gemma, no embedding model, no Ollama.
- **The profile's current owner pays.** People a profile is shared with see results and pay nothing. When a
  profile is handed to a new owner, the new owner's key is used from the next rating on.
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
  re-check at today's escalation volume (~10/day × ~$0.018). First rating of 451 open calls ≈ $0.50.
- Rating quality on 30 labelled calls (not blind): Haiku topic-AUC 0.972/0.993, Sonnet 0.955, Gemma 0.94–0.96.
  These cannot be told apart on 30 calls; a blind-labelled test is still owed and is not blocked by this work.

## Part 1 — Keys

**Storage (envelope encryption).**

- New table `user_api_keys`, one row per user: `user_id` (unique, FK users ON DELETE CASCADE), `provider`
  (`'anthropic'`), `ciphertext`, `nonce`, `wrapped_data_key`, `kek_id` (which master key wrapped it),
  `last4`, `status` (`working` | `rejected` | `out_of_credit` | `spend_limit`), `status_detail`,
  `checked_at`, `created_at`, `updated_at`.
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
5. A tip on the page: make a separate key for this app and set a monthly spend limit on it.
6. Before the first save the page states what saving starts: "Saving starts rating your N open calls, about
   $X." (Estimate from the per-rating figure above.)

**Using a key.** The drain job unwraps an owner's key once per drain run, holds it in memory for that run
only, and drops it. The key is never written to a log, an error message, an API response, `last_error`,
`raw_response`, or the browser after saving. Exceptions from the SDK are logged by type and status only.

**What this protects, stated honestly to users.** A stolen database or backup reveals no keys. A full takeover
of the running server or container does: whoever controls the app can do what the app does. Limits on that
damage: each user's spend limit, users can revoke a key in Anthropic's console, an alert on unusual vault
unwrap volume, and a hardened server (updates, only HTTPS open, no password logins).

## Part 2 — How a rating runs

**Picking work.** `claim_pending_jobs` claims only jobs whose profile's current owner (`profiles.created_by`)
has a key with status `working`. Jobs for other owners stay `pending`: not failed, no attempt used. When the
owner fixes the key, they are claimed on the next drain. That is the automatic catch-up.

**Rating one pair (`rank_pair`).**

1. The free rule gates, as today: timeline (closed), budget, TRL; `must_include` as today.
2. Haiku (`claude-haiku-5-5`) rates the pair with `enable_analysis=True` (topic, eligibility, exclusions,
   quotes, summary, things to check), on the owner's key.
3. If the outcome meets today's escalation rule (score ≥ `RANKING_ESCALATION_MIN_SCORE`, or eligibility
   `fail` with topic ≥ 3), Sonnet (`REMOTE_RANK_MODEL`) re-checks it on the owner's key and its result
   replaces Haiku's, as Sonnet replaces Gemma's today.
4. The embedding gate is removed.

**When Anthropic says no** (codes from claude-api skill `shared/error-codes.md`):

| Response | Key status | Effect |
|---|---|---|
| 401 `authentication_error`, 403 `permission_error` | `rejected` | owner paused, job back to `pending`, no attempt used |
| 402 `billing_error` | `out_of_credit` | same |
| 429 with `error.details.error_code == "enforced_spend_limit_reached"` | `spend_limit` | same |
| other 429, 500, 529, timeouts | unchanged | retried later as today (service failure) |
| reply unusable (refusal, cut off, bad JSON) | unchanged | as today's parse failure for that pair |

PREDICTED (not run): whether a spend limit the *user* sets on their key returns the same
`enforced_spend_limit_reached` code as the tier cap. Check against a real key with a $0 limit before relying on it;
until then any non-retryable 429 also pauses the owner.

A paused owner's key is re-checked with the free `GET /v1/models` at most once an hour; a `working` answer
alone does not lift `out_of_credit`/`spend_limit` (it cannot see credit), so those lift when the owner
presses "Try again" on Settings or replaces the key, and the next real rating confirms.

**Per-owner safety cap.** Today's app-wide `RANKING_REMOTE_DAILY_CAP` becomes a per-owner daily cap for
Sonnet, plus a new per-owner daily cap for Haiku. They exist to stop a bug in our code from running up a
user's bill; the user's own spend limit is the main guard. Hitting the cap leaves jobs pending until the next
day and shows on the owner's banner.

**Funder choice.** Each profile stores the sources it has switched **off** (`excluded_sources`, a list of
source keys). Anything not listed is on, so a new source is on for every profile automatically.

- Enqueue paths (`enqueue_for_pair`, `bulk_enqueue_for_calls`, `reconcile_missing_rankings`) skip pairs whose
  call's source is excluded for that profile.
- The calls list hides calls from excluded sources for that profile (existing rankings are kept, not deleted).
- Switching a source back on queues its missing pairs through `reconcile_missing_rankings`.

**Freshness.** The scoring fingerprint (`ScoringConfig.fingerprint`, `ranking/freshness.py`) hashes
`local_model`; it becomes the rating model (Haiku), and the embedding thresholds and `logprobs_enabled` leave
it. That change makes every pair due once — wanted: that is the switch-over. Key status and key presence must
**not** be hashed (today's `remote_enabled` is deliberately not hashed; same rule), so a pause or a new key
never forces a re-rate.

## Part 3 — What people see

- **No key yet:** the user can sign in and look around, and create a profile by hand. "Build from my
  publications" needs a key (it now uses Haiku, paid by the creator). Their profiles show: "Add your
  Anthropic key in Settings to start matching."
- **Owner whose key stopped working:** a banner on their profiles and calls list, e.g. "Your Anthropic key
  stopped working (out of credit) on 3 Dec. Matching is paused. 37 new calls are waiting. [Fix in Settings]".
  The count is the owner's pending jobs.
- **Viewer of a shared profile:** "Matching is paused: the owner's key isn't working." No reason given.
- **Profile handover:** if the new owner has no working key, the transfer dialog warns that matching will pause
  until they add one. A rating already in flight at the handover finishes on the old owner's key.
- **Old ratings** (Gemma, Sonnet) stay visible with their model label until the pair is re-rated.
- **Cost line per profile:** "This month: 412 ratings, about $0.52 (Haiku $0.41, Sonnet $0.11). Your real bill
  is in your Anthropic account." Computed from each reply's token usage times the price list; labelled an
  estimate.
- No email alerts in this design (email is in dry-run on the live app). The banner is the alert.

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
- Profile bootstrap moves from Gemma to Haiku on the creator's key.
- The app-wide `ANTHROPIC_API_KEY` is no longer used for ranking. No shared fallback key.
- `docs/ARCHITECTURE.md` and the `CLAUDE.md` "LLM" section are updated in the commits that change them.

## Contract tests (all with a fake Anthropic transport; no real calls, no cost)

1. **No leak.** Save a key, run ratings that succeed and that fail with each error class above, then search
   every captured log record, API response body, job `last_error` and stored `raw_response` for the key
   string: zero hits. Proven to bite by a deliberate leak (log the key once) that must turn it red.
2. **The right person pays.** A pair is rated only with its profile's current owner's key. After a handover
   the next rating uses the new owner's key. Two owners, two keys, the fake records which key each request
   carried.
3. **A pause pauses.** With a `rejected`/`out_of_credit`/`spend_limit` key, the owner's jobs stay `pending`
   with unchanged `attempts` across several drains; other owners' jobs are rated. Fixing the key rates all
   waiting jobs.
4. **Funder choice.** An excluded source queues nothing for that profile and its calls are hidden; switching it
   back on queues exactly the missing pairs. A newly added source is on for an existing profile.
5. **Caps hold per owner.** One owner at the cap does not stop another owner's ratings.
6. **Write-only.** No API route returns more of a key than `last4`; checked over the whole route table, not a
   hand-picked list.
7. **Freshness.** Adding, breaking or fixing a key does not change any fingerprint; switching the rating model
   does.

## Build order (each slice works and ships on its own)

1. Keys: table, envelope encryption with the stand-in master key, Settings page (save, check, replace,
   delete). Nothing uses the keys yet.
2. Rating on the owner's key: Haiku rates, Sonnet re-checks, pause and banners, per-owner caps, the
   fingerprint change.
3. Funder choice per profile.
4. Remove Ollama and embeddings; bootstrap on Haiku.
5. Cost line.

Azure Key Vault replaces the stand-in master key as part of the Azure move. Nothing is deployed without the
user's word.

## Open, to settle in the plan

- The exact per-owner cap values (today's app-wide Sonnet cap is `RANKING_REMOTE_DAILY_CAP`).
- Whether a user-set spend limit returns `enforced_spend_limit_reached` (see Part 2).
- Haiku `effort`: the 2026-12-02 trial used the app's `REMOTE_RANK_EFFORT` ("high"); keep unless measured
  otherwise.
