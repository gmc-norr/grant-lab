# Per-user keys, slice 2: funder choice per profile — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A profile's owner can switch funders (sources) off and on for that profile. A switched-off funder's
calls are never queued for rating for that profile, and they do not show in its inbox, its archive or its
digest. New funders are on by default.

**Architecture:** One new table, `profile_excluded_sources` (profile, source), holds the switched-off pairs.
No row means on. A new module `grant_lab/profiles/funders.py` owns the rule: one SQL predicate for the read
surfaces, a check for the queue and the worker, and `set_excluded_sources`, which drops pending jobs when a
funder goes off and queues the missing pairs when it comes back on. Every path that queues jobs filters
on the table. Two routes, `GET` and `PUT /api/profiles/{id}/funders`, back a new "Funders to match" card
on the profile page.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 + Alembic (Postgres 16), pytest + testcontainers,
React 19 + Mantine + TanStack Query, vitest.

**Spec:** `docs/superpowers/specs/2026-12-03-per-user-keys-hosted-ranking-design.md` (rev 2, `6f4198aa`),
Part 2 "Funder choice", contract test 7, and build-order slice 2. Slice 1 (keys) is merged on local master
at `8cbf4867`.

**Where this plan departs from the spec's wording, and why** (each is the user's to overrule):

1. **A row table, not an `excluded_sources` list column on `profiles`.** The spec says each profile
   "stores the sources it has switched off (`excluded_sources`, a list of source keys)". A column on
   `profiles` would fire that table's `onupdate=func.now()` on every switch. `profiles.updated_at` is read
   by the freshness rule's legacy arm (`cr.ranked_at >= p.updated_at` in `ranking/freshness.py`), so a
   funder switch would make that profile's legacy-stamped pairs due again. On the live database on
   2026-12-04 that is 17 of 843 rankings. A table with foreign keys also cannot hold a slug that names no
   source. The behaviour the spec asks for is unchanged: only switched-off sources are stored, and a new
   source is on for every profile.
2. **Saved and Hidden still show calls from a switched-off funder.** The spec says "the calls list hides
   calls from excluded sources". This plan hides them in the inbox and the archive. Saved and Hidden list
   the user's own decisions, and the code already refuses to let a saved call vanish when it closes (D1 in
   `web/dashboard.py`). The same reason applies here.
3. **The weekly digest skips switched-off funders too.** The spec names only the calls list. A digest that
   mails calls from a funder the owner switched off would contradict the switch.
4. **The worker skips a claimed job whose funder was switched off.** The spec puts this in the slice 4
   pre-flight check. Switching off deletes only `pending` jobs, and a drain claims a batch of up to 10 jobs
   before it works through them. Without this check those jobs would still be rated. It is a few lines,
   and slice 4 folds it into the full pre-flight.

**Left out on purpose:** the "Funder" dropdown on the calls page still lists every source; choosing a
switched-off one shows an empty inbox. The first-save cost estimate (slice 4) is what counts only
switched-on funders.

## Global Constraints

- No Anthropic or Ollama network call anywhere in tests. Rating in tests goes through
  `tests/freshness_helpers.py::ollama_clean()` (an `httpx.MockTransport`).
- Switching a funder must never change any fingerprint and never move `profiles.updated_at`. Contract
  test 12 in the spec: key and funder state are not hashed.
- Existing rankings are never deleted by a funder switch. They stay, hidden from the inbox and archive.
- Unknown funder slugs are refused with one 400, `"unknown funder"`, and nothing is written.
- Owner-only: the funder routes go through `web/api/profiles.py::_profile_for_edit` (owner or admin; a
  viewer gets 403, someone who cannot read the profile gets 404).
- New tests that build an app use the `make_app` or `test_client_factory` fixture, never a bare
  `TestClient(create_app())`.
- Commit titles name the change. End every commit message with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `cd` into the worktree at the start of every shell command (`cd $W && …`). The shell's working directory
  resets between calls.
- Never `ruff format` a directory; format the files you changed by name.
- Never use `-n auto`; the fast suite is `uv run pytest -n 16 --dist loadfile`.
- Mutation checks: back up with `cp`, restore with `cp`, confirm with `cmp`, run with
  `PYTHONDONTWRITEBYTECODE=1`. Never read an exit code through `| tail`.
- Never `cat`, `tail` or print any `.env` file.
- Do not merge, push or deploy. The user decides.

---

### Task 0: Worktree and baseline

**Files:** none changed.

- [ ] **Step 1: Create the worktree from local master**

```bash
cd /home/parlar_ai/dev/grant-lab && git check-ignore -q .worktrees && git worktree add .worktrees/per-user-keys-s2 -b feat/per-user-keys-s2 master && git -C .worktrees/per-user-keys-s2 log --oneline -1
```

Expected: the commit that adds this plan, or a later commit on local master. Write that sha down as `BASE`.

From here on `W=/home/parlar_ai/dev/grant-lab/.worktrees/per-user-keys-s2`.

- [ ] **Step 2: Install frontend packages** (a fresh worktree has none)

```bash
cd $W && . "$HOME/.nvm/nvm.sh" && nvm use 22 >/dev/null && pnpm -C frontend install --frozen-lockfile
```

- [ ] **Step 3: Measure the base**

```bash
cd $W && uv run pytest -n 16 --dist loadfile -q 2>&1 | tail -3 ; echo "exit=${PIPESTATUS[0]}"
cd $W && pnpm -C frontend test 2>&1 | tail -5
```

Record the backend pass count, and check `0 skipped`, `0 xfailed`, `exit=0`. Record the frontend test
count. Later tasks state test counts as **deltas** against these numbers. Do not copy a total from
anywhere else.

---

### Task 1: The `profile_excluded_sources` table and the read rule

**Files:**
- Modify: `src/grant_lab/db/models/profiles.py` (new class at the end)
- Modify: `src/grant_lab/db/models/__init__.py` (export it)
- Create: `alembic/versions/0087_profile_excluded_sources.py`
- Create: `src/grant_lab/profiles/funders.py`
- Modify: `docs/ARCHITECTURE.md` (regenerated, never hand-edited)
- Test: `tests/test_profile_funders_rule.py`

**Interfaces:**
- Produces:
  - model `ProfileExcludedSource` (table `profile_excluded_sources`; columns `profile_id`, `source_id`,
    `created_at`; primary key `(profile_id, source_id)`)
  - `switched_off_for(profile_id: int) -> ColumnElement[bool]`: true for a `Call` row whose source is
    switched off for that profile. Use it in a `WHERE` over `calls`; `~switched_off_for(pid)` keeps the
    calls the profile is matched against.
  - `call_switched_off(session: Session, *, profile_id: int, call_id: int) -> bool`

- [ ] **Step 1: Write the failing test**

Create `tests/test_profile_funders_rule.py`:

```python
"""Per-user keys spec, Part 2 "Funder choice": the stored rule and its two readers."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from grant_lab.db.models import Call, ProfileExcludedSource, Source
from grant_lab.profiles.funders import call_switched_off, switched_off_for
from tests.freshness_helpers import make_call, make_profile


@pytest.fixture()
def session(pg_session_factory):
    with pg_session_factory() as s:
        yield s


def _source_id(session, slug: str) -> int:
    return session.execute(select(Source.id).where(Source.slug == slug)).scalar_one()


def _switch_off(session, profile_id: int, slug: str) -> None:
    session.add(ProfileExcludedSource(profile_id=profile_id, source_id=_source_id(session, slug)))
    session.flush()


def test_a_row_switches_one_source_off_for_one_profile(session):
    p1, p2 = make_profile(session), make_profile(session)
    v = make_call(session, source_slug="vinnova")
    e = make_call(session, source_slug="eu_portal")
    _switch_off(session, p1.id, "vinnova")

    assert call_switched_off(session, profile_id=p1.id, call_id=v.id) is True
    assert call_switched_off(session, profile_id=p1.id, call_id=e.id) is False
    assert call_switched_off(session, profile_id=p2.id, call_id=v.id) is False


def test_the_predicate_filters_calls_per_profile(session):
    p1, p2 = make_profile(session), make_profile(session)
    v = make_call(session, source_slug="vinnova")
    e = make_call(session, source_slug="eu_portal")
    _switch_off(session, p1.id, "vinnova")

    def kept(pid: int) -> set[int]:
        return set(session.scalars(select(Call.id).where(~switched_off_for(pid))))

    assert kept(p1.id) == {e.id}
    assert kept(p2.id) == {v.id, e.id}


def test_a_new_source_is_on_for_a_profile_that_switched_another_off(session):
    p = make_profile(session)
    _switch_off(session, p.id, "vinnova")
    session.add(Source(name="New Funder", slug="new_funder"))
    session.flush()
    c = make_call(session, source_slug="new_funder")

    assert call_switched_off(session, profile_id=p.id, call_id=c.id) is False


def test_deleting_a_source_deletes_its_switches(session):
    p = make_profile(session)
    session.add(Source(name="Gone Funder", slug="gone_funder"))
    session.flush()
    _switch_off(session, p.id, "gone_funder")
    session.execute(Source.__table__.delete().where(Source.slug == "gone_funder"))
    session.flush()

    assert session.scalars(select(ProfileExcludedSource)).all() == []
```

- [ ] **Step 2: Run it and see it fail**

Run: `cd $W && uv run pytest tests/test_profile_funders_rule.py -q`
Expected: collection error, `cannot import name 'ProfileExcludedSource'`.

- [ ] **Step 3: Add the model**

Append to `src/grant_lab/db/models/profiles.py` (every name it uses is already imported there):

```python
class ProfileExcludedSource(Base):
    """A funder (source) switched OFF for one profile.

    Per-user keys spec, Part 2 "Funder choice": a profile stores only the
    sources it has switched off, so a source added later is on for every
    profile with no backfill. A row table, not a list column on `profiles`:
    writing any column of `profiles` fires its `onupdate` and moves
    `updated_at`, which the freshness rule's legacy arm reads
    (ranking/freshness.py), so a funder switch would make that profile's
    legacy-stamped pairs due again.
    """

    __tablename__ = "profile_excluded_sources"

    profile_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
```

In `src/grant_lab/db/models/__init__.py`, add `ProfileExcludedSource` to the
`from grant_lab.db.models.profiles import (…)` list and to `__all__`, each in alphabetical place next to
`ProfileViewer`.

- [ ] **Step 4: Add the migration**

Create `alembic/versions/0087_profile_excluded_sources.py`:

```python
"""profile_excluded_sources: funders switched off per profile

Revision ID: 0087
Revises: 0086

Spec docs/superpowers/specs/2026-12-03-per-user-keys-hosted-ranking-design.md,
Part 2 "Funder choice". One row per (profile, source) the owner switched OFF.
No row means on, so a new source is on for every profile without a backfill.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "profile_excluded_sources",
        sa.Column(
            "profile_id",
            sa.BigInteger(),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "source_id",
            sa.BigInteger(),
            sa.ForeignKey("sources.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def downgrade() -> None:
    op.drop_table("profile_excluded_sources")
```

- [ ] **Step 5: Add the rule module**

Create `src/grant_lab/profiles/funders.py`:

```python
"""Which funders (sources) a profile is matched against.

Spec docs/superpowers/specs/2026-12-03-per-user-keys-hosted-ranking-design.md,
Part 2 "Funder choice". A profile stores only the sources switched OFF
(table profile_excluded_sources); no row means on. Every path that queues a
rating job and every surface that lists a profile's calls reads the rule
through this module, except the two raw-SQL queueing statements
(ranking/freshness.py::enqueue_stale_pairs, ranking/backfill.py), which name
the table directly.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, exists, select
from sqlalchemy.orm import Session

from grant_lab.db.models import Call, ProfileExcludedSource


def switched_off_for(profile_id: int) -> ColumnElement[bool]:
    """True for a `Call` row whose source is switched off for `profile_id`.

    Correlates on Call.source_id, so it belongs in a WHERE over `calls`:
    `.where(~switched_off_for(pid))` keeps the calls the profile is matched
    against."""
    return exists().where(
        ProfileExcludedSource.profile_id == profile_id,
        ProfileExcludedSource.source_id == Call.source_id,
    )


def call_switched_off(session: Session, *, profile_id: int, call_id: int) -> bool:
    """Is this call's source switched off for this profile?"""
    hit = session.scalar(select(Call.id).where(Call.id == call_id, switched_off_for(profile_id)))
    return hit is not None
```

- [ ] **Step 6: Run the tests, the schema-drift test and the architecture map**

```bash
cd $W && uv run pytest tests/test_profile_funders_rule.py tests/test_schema_drift.py -q
cd $W && uv run python scripts/gen_architecture.py && git diff --stat docs/ARCHITECTURE.md && uv run pytest tests/architecture -q
```

Expected: 4 new tests pass; schema drift passes; `docs/ARCHITECTURE.md` changes (the new table and its
two foreign keys); the architecture tests pass.

- [ ] **Step 7: Prove the predicate test bites**

Back up `src/grant_lab/profiles/funders.py` with `cp`, change `ProfileExcludedSource.profile_id ==
profile_id` to `ProfileExcludedSource.profile_id != profile_id`, run
`cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_profile_funders_rule.py -q; echo "exit=$?"`.
Expected: `exit=1`. Restore with `cp`, confirm with `cmp`, rerun: `exit=0`.

- [ ] **Step 8: Commit**

```bash
cd $W && uv run ruff check src tests && uv run ruff format src/grant_lab/profiles/funders.py src/grant_lab/db/models/profiles.py alembic/versions/0087_profile_excluded_sources.py tests/test_profile_funders_rule.py && uv run mypy
cd $W && git add src/grant_lab/db/models/profiles.py src/grant_lab/db/models/__init__.py alembic/versions/0087_profile_excluded_sources.py src/grant_lab/profiles/funders.py docs/ARCHITECTURE.md tests/test_profile_funders_rule.py && git commit -m "feat(funders): store the funders a profile switches off, in profile_excluded_sources

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Every queueing path and the worker respect the switch

**Files:**
- Modify: `src/grant_lab/ranking/freshness.py` (`_profile_rows`, `enqueue_stale_pairs`)
- Modify: `src/grant_lab/ranking/backfill.py` (`backfill_profile`)
- Modify: `src/grant_lab/ranking/queue.py` (`enqueue_for_pair`)
- Modify: `src/grant_lab/ranking/worker.py` (`drain_queue`, the per-job checks)
- Test: `tests/test_ranking_funder_choice.py`

**Interfaces:**
- Consumes: `ProfileExcludedSource`, `call_switched_off` (Task 1).
- Produces: `enqueue_stale_pairs(session, *, ctx, call_ids=None, profile_ids: list[int] | None = None) -> int`.
  `profile_ids=None` means every active profile, as before. A list limits the candidates to those
  profiles, and an empty list returns 0.

The four queueing paths the spec names, and where each is covered:

| Path | How it queues | Covered by |
|---|---|---|
| `bulk_enqueue_for_calls` (ingest) | `enqueue_stale_pairs(call_ids=[…])` | the SQL filter |
| `reconcile_missing_rankings` (04:00) | `enqueue_stale_pairs(call_ids=None)` | the SQL filter |
| `backfill_profile` (profile edit, finished bootstrap, admin "Re-rank everything") | its own `INSERT … SELECT` | its own filter |
| `enqueue_for_pair` (only `scripts/seed_dev_data.py` and tests call it today) | one `INSERT` | `call_switched_off` |

- [ ] **Step 1: Write the failing tests**

Create `tests/test_ranking_funder_choice.py`:

```python
"""Spec contract test 7 (queueing half): a switched-off source queues nothing for
that profile through every queueing path, and the worker never rates it."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from grant_lab.db.models import (
    CallRanking,
    ProfileExcludedSource,
    RankingJob,
    RankingJobStatus,
    Source,
)
from grant_lab.ranking.backfill import backfill_profile
from grant_lab.ranking.freshness import enqueue_stale_pairs
from grant_lab.ranking.queue import enqueue_for_pair
from grant_lab.ranking.worker import drain_queue
from tests.freshness_helpers import ctx_for, enqueue_job, make_call, make_profile, ollama_clean


@pytest.fixture()
def session(pg_session_factory):
    with pg_session_factory() as s:
        yield s


def _switch_off(session, profile_id: int, slug: str) -> None:
    sid = session.execute(select(Source.id).where(Source.slug == slug)).scalar_one()
    session.add(ProfileExcludedSource(profile_id=profile_id, source_id=sid))
    session.flush()


def _pending(session) -> set[tuple[int, int]]:
    return {
        (j.call_id, j.profile_id)
        for j in session.execute(
            select(RankingJob).where(RankingJob.status == RankingJobStatus.PENDING)
        ).scalars()
    }


@pytest.fixture()
def world(session):
    """p_off has Vinnova switched off; p_on has nothing switched off."""
    p_off, p_on = make_profile(session), make_profile(session)
    v = make_call(session, source_slug="vinnova")
    e = make_call(session, source_slug="eu_portal")
    _switch_off(session, p_off.id, "vinnova")
    return p_off, p_on, v, e


def test_the_nightly_repair_skips_a_switched_off_pair(session, world):
    p_off, p_on, v, e = world
    enqueue_stale_pairs(session, ctx=ctx_for())
    assert _pending(session) == {(e.id, p_off.id), (v.id, p_on.id), (e.id, p_on.id)}


def test_an_ingest_skips_a_switched_off_pair(session, world):
    p_off, p_on, v, e = world
    enqueue_stale_pairs(session, ctx=ctx_for(), call_ids=[v.id, e.id])
    assert _pending(session) == {(e.id, p_off.id), (v.id, p_on.id), (e.id, p_on.id)}


def test_profile_ids_limits_the_candidates(session, world):
    p_off, p_on, v, e = world
    assert enqueue_stale_pairs(session, ctx=ctx_for(), profile_ids=[]) == 0
    enqueue_stale_pairs(session, ctx=ctx_for(), profile_ids=[p_on.id])
    assert _pending(session) == {(v.id, p_on.id), (e.id, p_on.id)}


def test_backfill_after_a_profile_edit_skips_a_switched_off_source(
    session, pg_session_factory, world
):
    p_off, _p_on, v, e = world
    session.commit()
    assert backfill_profile(session_factory=pg_session_factory, profile_id=p_off.id) == 1
    with pg_session_factory() as fresh:
        assert _pending(fresh) == {(e.id, p_off.id)}


def test_enqueue_for_pair_refuses_a_switched_off_pair(session, world):
    p_off, p_on, v, _e = world
    assert enqueue_for_pair(session, call_id=v.id, profile_id=p_off.id) is False
    assert enqueue_for_pair(session, call_id=v.id, profile_id=p_on.id) is True
    assert _pending(session) == {(v.id, p_on.id)}


def test_the_worker_skips_a_job_whose_source_was_switched_off_after_queueing(
    session, pg_session_factory, world
):
    """The control pair (p_on) is rated in the same drain, which proves the
    drain really runs; the switched-off pair gets no ranking and is DONE with
    no attempt used."""
    p_off, p_on, v, _e = world
    off_job = enqueue_job(session, call_id=v.id, profile_id=p_off.id)
    enqueue_job(session, call_id=v.id, profile_id=p_on.id)
    session.commit()

    drain_queue(
        session_factory=pg_session_factory,
        client=ollama_clean(),
        embedding_threshold=0.0,
        batch_size=5,
    )

    with pg_session_factory() as fresh:
        assert fresh.get(CallRanking, (v.id, p_on.id)) is not None
        assert fresh.get(CallRanking, (v.id, p_off.id)) is None
        job = fresh.get(RankingJob, off_job)
        assert job.status == RankingJobStatus.DONE
        assert job.attempts == 0
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd $W && uv run pytest tests/test_ranking_funder_choice.py -q`
Expected: `test_profile_ids_limits_the_candidates` fails with `TypeError` (no `profile_ids`); the other five
fail on their assertions, because the switched-off pairs are queued or rated.

- [ ] **Step 3: Filter `enqueue_stale_pairs` and add `profile_ids`**

In `src/grant_lab/ranking/freshness.py`, replace `_profile_rows` with:

```python
def _profile_rows(session: Session, profile_ids: list[int] | None = None):
    """Active profiles, column-limited: rank_fingerprint never reads the vector.
    tests/test_ranking_queue_row_parity.py pins that these rows hash like
    loaded Profiles. `profile_ids` limits the rows to those profiles."""
    stmt = select(
        Profile.id,
        Profile.name,
        Profile.kind,
        Profile.description,
        Profile.structured,
        Profile.budget_currency,
        Profile.embedding_fingerprint,
        Profile.embedding_model,
    ).where(Profile.is_active.is_(True))
    if profile_ids is not None:
        stmt = stmt.where(Profile.id.in_(profile_ids))
    return session.execute(stmt).all()
```

In `enqueue_stale_pairs`:

1. Change the signature to:

```python
def enqueue_stale_pairs(
    session: Session,
    *,
    ctx: FreshnessContext,
    call_ids: list[int] | None = None,
    profile_ids: list[int] | None = None,
) -> int:
```

2. Add this paragraph to the end of its docstring:

```
    `profile_ids=None` means every active profile; a list limits the candidates
    (a funder switched back on, profiles/funders.py). A pair whose call's source
    is switched off for its profile is never queued (per-user keys spec, Part 2
    "Funder choice").
```

3. Replace the first two statements of the body:

```python
    if call_ids is not None and not call_ids:
        return 0
    if profile_ids is not None and not profile_ids:
        return 0
    profiles = _profile_rows(session, profile_ids)
```

4. In the SQL text, directly after `WHERE p.is_active = true`, insert:

```sql
              -- Funder choice (per-user keys spec, Part 2): never queue a
              -- pair whose call's source is switched off for this profile.
              AND NOT EXISTS (
                SELECT 1 FROM profile_excluded_sources x
                JOIN calls fc ON fc.source_id = x.source_id
                WHERE x.profile_id = p.id AND fc.id = wc.call_id
              )
```

- [ ] **Step 4: Filter `backfill_profile`**

In `src/grant_lab/ranking/backfill.py`, replace the SQL text with:

```python
            text(
                """
                INSERT INTO ranking_jobs (call_id, profile_id, status)
                SELECT c.id, :profile_id, 'pending'
                FROM calls c
                WHERE (c.deadline IS NULL OR c.deadline > now())
                  -- Funder choice (per-user keys spec, Part 2).
                  AND NOT EXISTS (
                    SELECT 1 FROM profile_excluded_sources x
                    WHERE x.profile_id = :profile_id AND x.source_id = c.source_id
                  )
                ON CONFLICT (call_id, profile_id)
                  WHERE status IN ('pending', 'running') DO NOTHING
                """
            ),
```

The parentheses around the deadline test matter: without them `AND` binds tighter than `OR`, and every
no-deadline call would skip the funder filter.

Change the docstring's first line to
`"""Enqueue every OPEN call (deadline NULL or in the future) from a switched-on funder for this profile.`

- [ ] **Step 5: Guard `enqueue_for_pair`**

In `src/grant_lab/ranking/queue.py`, add `from grant_lab.profiles.funders import call_switched_off` to the
imports, add one sentence to the docstring ("Returns False without inserting when the call's source is
switched off for this profile (per-user keys spec, Part 2)."), and make these the first lines of the body:

```python
    if call_switched_off(session, profile_id=profile_id, call_id=call_id):
        return False
```

- [ ] **Step 6: Skip a claimed job in the worker**

In `src/grant_lab/ranking/worker.py`, add `from grant_lab.profiles.funders import call_switched_off` to the
imports. In `drain_queue`, directly after the `if not profile.is_active:` block (it ends with `continue`),
insert:

```python
                if call_switched_off(session, profile_id=profile_id, call_id=call_id):
                    # Funder choice (per-user keys spec, Part 2): the source was
                    # switched off after this job was queued. Switching off
                    # deletes PENDING jobs, but a claimed batch is already
                    # RUNNING. DONE, not FAILED, like the inactive profile
                    # above: nothing failed. Slice 4's pre-flight check absorbs
                    # this.
                    mark_done(session, job_id)
                    session.commit()
                    _logger.info(
                        "ranking.job_skipped_switched_off_source",
                        extra={
                            "event": "ranking_job_skipped_switched_off_source",
                            "job_id": job_id,
                            "profile_id": profile_id,
                        },
                    )
                    continue
```

- [ ] **Step 7: Run the new tests and the ranking tests they touch**

```bash
cd $W && uv run pytest tests/test_ranking_funder_choice.py tests/test_ranking_freshness_enqueue.py tests/test_ranking_queue.py tests/test_ranking_backfill.py tests/test_ranking_queue_row_parity.py tests/test_ranking_reconcile_staleness.py tests/test_ingestion_enqueues_rankings.py -n 4 --dist loadfile -q
```

Expected: all pass, 6 of them new.

- [ ] **Step 8: Prove the backfill parentheses matter**

Back up `src/grant_lab/ranking/backfill.py` with `cp`, delete the two parentheses around
`c.deadline IS NULL OR c.deadline > now()`, run
`cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_ranking_funder_choice.py -q; echo "exit=$?"`.
Expected: `exit=1` (`make_call` makes calls with no deadline, so the switched-off call is queued). Restore with
`cp`, confirm with `cmp`, rerun: `exit=0`.

- [ ] **Step 9: Commit**

```bash
cd $W && uv run ruff check src tests && uv run ruff format src/grant_lab/ranking/freshness.py src/grant_lab/ranking/backfill.py src/grant_lab/ranking/queue.py src/grant_lab/ranking/worker.py tests/test_ranking_funder_choice.py && uv run mypy
cd $W && git add src/grant_lab/ranking/freshness.py src/grant_lab/ranking/backfill.py src/grant_lab/ranking/queue.py src/grant_lab/ranking/worker.py tests/test_ranking_funder_choice.py && git commit -m "feat(funders): no queueing path or drain rates a call from a funder the profile switched off

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Switching a funder off and on

**Files:**
- Modify: `src/grant_lab/profiles/funders.py`
- Test: `tests/test_profile_funders_change.py`

**Interfaces:**
- Consumes: `enqueue_stale_pairs(…, profile_ids=…)` (Task 2), `FreshnessContext`
  (`ranking/freshness.py`).
- Produces:
  - `@dataclass(frozen=True) class FunderRow: slug: str; name: str; open_calls: int; included: bool`
  - `@dataclass(frozen=True) class FunderChange: switched_off: tuple[str, ...]; switched_on: tuple[str, ...]; dropped_jobs: int; queued_jobs: int`
  - `class UnknownFunderError(ValueError)` with attribute `slugs: list[str]`
  - `list_funders(session, *, profile_id: int) -> list[FunderRow]`, ordered by source name
  - `set_excluded_sources(session, *, profile_id: int, slugs: Iterable[str], ctx: FreshnessContext) -> FunderChange`.
    Does not commit.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_profile_funders_change.py`:

```python
"""Spec contract test 7 (switching half) and contract test 12 (no fingerprint moves)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from grant_lab.db.models import (
    CallRanking,
    Profile,
    ProfileExcludedSource,
    RankingJob,
    RankingJobStatus,
)
from grant_lab.profiles.fingerprint import call_rank_fingerprint, rank_fingerprint
from grant_lab.profiles.funders import (
    FunderChange,
    FunderRow,
    UnknownFunderError,
    list_funders,
    set_excluded_sources,
)
from tests.freshness_helpers import ctx_for, enqueue_job, make_call, make_profile

PAST = datetime(2020, 1, 1, tzinfo=UTC)


@pytest.fixture()
def session(pg_session_factory):
    with pg_session_factory() as s:
        yield s


def _jobs(session) -> set[tuple[int, int, str]]:
    return {
        (j.call_id, j.profile_id, j.status)
        for j in session.execute(select(RankingJob)).scalars()
    }


def _current_ranking(session, call, profile, ctx) -> None:
    session.add(
        CallRanking(
            call_id=call.id,
            profile_id=profile.id,
            aggregate_score=60,
            rationale="",
            model="m",
            prompt_version="v5.0",
            raw_response={},
            profile_fingerprint=rank_fingerprint(profile),
            call_fingerprint=call_rank_fingerprint(call),
            scoring_fingerprint=ctx.scoring.fingerprint(),
        )
    )
    session.flush()


def test_list_funders_counts_open_calls_and_starts_all_on(session):
    p = make_profile(session)
    make_call(session, source_slug="vinnova")
    make_call(session, source_slug="vinnova")
    make_call(session, source_slug="vinnova", deadline=PAST)
    make_call(session, source_slug="eu_portal")

    assert list_funders(session, profile_id=p.id) == [
        FunderRow(slug="eu_portal", name="EU Funding & Tenders Portal", open_calls=1, included=True),
        FunderRow(slug="vinnova", name="Vinnova", open_calls=2, included=True),
    ]


def test_switching_off_drops_only_that_profiles_pending_jobs_for_that_source(session):
    p1, p2 = make_profile(session), make_profile(session)
    v = make_call(session, source_slug="vinnova")
    v_running = make_call(session, source_slug="vinnova")
    e = make_call(session, source_slug="eu_portal")
    enqueue_job(session, call_id=v.id, profile_id=p1.id)
    enqueue_job(session, call_id=e.id, profile_id=p1.id)
    enqueue_job(session, call_id=v.id, profile_id=p2.id)
    running = session.get(RankingJob, enqueue_job(session, call_id=v_running.id, profile_id=p1.id))
    running.status = RankingJobStatus.RUNNING
    session.flush()

    change = set_excluded_sources(session, profile_id=p1.id, slugs=["vinnova"], ctx=ctx_for())

    assert change == FunderChange(
        switched_off=("vinnova",), switched_on=(), dropped_jobs=1, queued_jobs=0
    )
    assert _jobs(session) == {
        (e.id, p1.id, "pending"),
        (v.id, p2.id, "pending"),
        # A claimed job is left to the worker, which skips it (Task 2).
        (v_running.id, p1.id, "running"),
    }
    rows = {r.slug: r.included for r in list_funders(session, profile_id=p1.id)}
    assert rows == {"eu_portal": True, "vinnova": False}


def test_switching_back_on_queues_exactly_the_missing_pairs(session):
    ctx = ctx_for()
    p1, p2 = make_profile(session), make_profile(session)
    set_excluded_sources(session, profile_id=p1.id, slugs=["vinnova"], ctx=ctx)
    v_rated = make_call(session, source_slug="vinnova")
    v_missing = make_call(session, source_slug="vinnova")
    make_call(session, source_slug="vinnova", deadline=PAST)
    make_call(session, source_slug="eu_portal")
    _current_ranking(session, v_rated, p1, ctx)

    change = set_excluded_sources(session, profile_id=p1.id, slugs=[], ctx=ctx)

    assert change == FunderChange(
        switched_off=(), switched_on=("vinnova",), dropped_jobs=0, queued_jobs=1
    )
    # Not the rated pair (its ranking is current), not the closed call, not the
    # EU call (never switched off), and nothing for p2.
    assert _jobs(session) == {(v_missing.id, p1.id, "pending")}
    assert p2.id not in {pid for _c, pid, _s in _jobs(session)}


def test_the_same_list_twice_changes_nothing(session):
    p = make_profile(session)
    set_excluded_sources(session, profile_id=p.id, slugs=["vinnova"], ctx=ctx_for())
    again = set_excluded_sources(session, profile_id=p.id, slugs=["vinnova", "vinnova"], ctx=ctx_for())
    assert again == FunderChange(switched_off=(), switched_on=(), dropped_jobs=0, queued_jobs=0)


def test_an_unknown_slug_is_refused_and_nothing_is_written(session):
    p = make_profile(session)
    with pytest.raises(UnknownFunderError) as err:
        set_excluded_sources(session, profile_id=p.id, slugs=["vinnova", "nope"], ctx=ctx_for())
    assert err.value.slugs == ["nope"]
    assert session.scalars(select(ProfileExcludedSource)).all() == []


def test_switching_moves_no_fingerprint_and_not_updated_at(session, pg_session_factory):
    """Spec contract test 12: funder state is not hashed, and profiles.updated_at
    (read by the freshness rule's legacy arm) does not move."""
    p = make_profile(session)
    session.commit()
    with pg_session_factory() as before:
        prof = before.get(Profile, p.id)
        fp_before, updated_before = rank_fingerprint(prof), prof.updated_at

    set_excluded_sources(session, profile_id=p.id, slugs=["vinnova"], ctx=ctx_for())
    session.commit()
    set_excluded_sources(session, profile_id=p.id, slugs=[], ctx=ctx_for())
    session.commit()

    with pg_session_factory() as after:
        prof = after.get(Profile, p.id)
        assert rank_fingerprint(prof) == fp_before
        assert prof.updated_at == updated_before
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd $W && uv run pytest tests/test_profile_funders_change.py -q`
Expected: collection error, `cannot import name 'FunderChange'`.

- [ ] **Step 3: Implement**

In `src/grant_lab/profiles/funders.py`, replace the imports with:

```python
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import ColumnElement, CursorResult, delete, exists, func, or_, select
from sqlalchemy.orm import Session

from grant_lab.db.models import (
    Call,
    ProfileExcludedSource,
    RankingJob,
    RankingJobStatus,
    Source,
)
from grant_lab.ranking.freshness import FreshnessContext, enqueue_stale_pairs
```

and append:

```python
@dataclass(frozen=True)
class FunderRow:
    slug: str
    name: str
    open_calls: int
    included: bool


@dataclass(frozen=True)
class FunderChange:
    switched_off: tuple[str, ...]
    switched_on: tuple[str, ...]
    dropped_jobs: int
    queued_jobs: int


class UnknownFunderError(ValueError):
    def __init__(self, slugs: list[str]) -> None:
        super().__init__("unknown funder")
        self.slugs = slugs


def _open() -> ColumnElement[bool]:
    return or_(Call.deadline.is_(None), Call.deadline > func.now())


def _switched_off_ids(session: Session, profile_id: int) -> set[int]:
    return set(
        session.scalars(
            select(ProfileExcludedSource.source_id).where(
                ProfileExcludedSource.profile_id == profile_id
            )
        )
    )


def list_funders(session: Session, *, profile_id: int) -> list[FunderRow]:
    """Every source, with its open-call count and whether this profile uses it."""
    off = _switched_off_ids(session, profile_id)
    open_counts = {
        source_id: n
        for source_id, n in session.execute(
            select(Call.source_id, func.count()).where(_open()).group_by(Call.source_id)
        )
    }
    return [
        FunderRow(
            slug=s.slug,
            name=s.name,
            open_calls=open_counts.get(s.id, 0),
            included=s.id not in off,
        )
        for s in session.scalars(select(Source).order_by(Source.name))
    ]


def set_excluded_sources(
    session: Session, *, profile_id: int, slugs: Iterable[str], ctx: FreshnessContext
) -> FunderChange:
    """Make `slugs` exactly the sources switched off for this profile. Does not commit.

    The caller holds the profile row lock (web/api/profiles.py::_profile_for_edit),
    so two writers for one profile cannot interleave.

    Switching a source off deletes this profile's PENDING jobs for it. A RUNNING
    job is skipped by the worker (ranking/worker.py). Switching a source on
    queues this profile's stale pairs for that source's open calls through the
    nightly repair's freshness rule, so a pair whose ranking is still current is
    not rated again. Rankings are never deleted.
    """
    by_slug = {slug: sid for slug, sid in session.execute(select(Source.slug, Source.id))}
    wanted_slugs = set(slugs)
    unknown = sorted(wanted_slugs - by_slug.keys())
    if unknown:
        raise UnknownFunderError(unknown)
    slug_of = {sid: slug for slug, sid in by_slug.items()}
    wanted = {by_slug[s] for s in wanted_slugs}
    current = _switched_off_ids(session, profile_id)
    off_ids = wanted - current
    on_ids = current - wanted

    if on_ids:
        session.execute(
            delete(ProfileExcludedSource)
            .where(
                ProfileExcludedSource.profile_id == profile_id,
                ProfileExcludedSource.source_id.in_(on_ids),
            )
            .execution_options(synchronize_session=False)
        )
    for sid in sorted(off_ids):
        session.add(ProfileExcludedSource(profile_id=profile_id, source_id=sid))
    session.flush()

    dropped = 0
    if off_ids:
        result = session.execute(
            delete(RankingJob)
            .where(
                RankingJob.profile_id == profile_id,
                RankingJob.status == RankingJobStatus.PENDING,
                RankingJob.call_id.in_(select(Call.id).where(Call.source_id.in_(off_ids))),
            )
            .execution_options(synchronize_session=False)
        )
        dropped = cast("CursorResult[Any]", result).rowcount or 0

    queued = 0
    if on_ids:
        call_ids = list(
            session.scalars(select(Call.id).where(Call.source_id.in_(on_ids), _open()))
        )
        queued = enqueue_stale_pairs(
            session, ctx=ctx, call_ids=call_ids, profile_ids=[profile_id]
        )

    return FunderChange(
        switched_off=tuple(sorted(slug_of[s] for s in off_ids)),
        switched_on=tuple(sorted(slug_of[s] for s in on_ids)),
        dropped_jobs=dropped,
        queued_jobs=queued,
    )
```

- [ ] **Step 4: Run them and the Task 1–2 tests**

```bash
cd $W && uv run pytest tests/test_profile_funders_change.py tests/test_profile_funders_rule.py tests/test_ranking_funder_choice.py -q
```

Expected: all pass, 6 of them new in this task. An import cycle would show here as an `ImportError`
(`profiles.funders` now imports `ranking.freshness`, and `ranking.queue` imports `profiles.funders`;
`ranking.freshness` imports neither).

- [ ] **Step 5: Prove the "exactly the missing pairs" test bites**

Back up `src/grant_lab/profiles/funders.py` with `cp`, change `profile_ids=[profile_id]` to
`profile_ids=None`, run
`cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_profile_funders_change.py -q; echo "exit=$?"`.
Expected: `exit=1` (p2's pairs get queued). Restore with `cp`, confirm with `cmp`, rerun: `exit=0`.

- [ ] **Step 6: Commit**

```bash
cd $W && uv run ruff check src tests && uv run ruff format src/grant_lab/profiles/funders.py tests/test_profile_funders_change.py && uv run mypy
cd $W && git add src/grant_lab/profiles/funders.py tests/test_profile_funders_change.py && git commit -m "feat(funders): switching a funder off drops its queued jobs; switching it on queues only the missing pairs

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: `GET` and `PUT /api/profiles/{id}/funders`

**Files:**
- Modify: `src/grant_lab/web/api/profiles.py`
- Modify: `tests/architecture/app_routes.txt` (one line)
- Modify: `tests/architecture/test_route_surface.py` (`_BASELINE_SIZE` 52 → 53, with a comment line)
- Modify: `tests/architecture/test_profile_access_single_source.py` (two delegation pins, written twice)
- Test: `tests/test_api_profile_funders.py`

**Interfaces:**
- Consumes: `list_funders`, `set_excluded_sources`, `UnknownFunderError` (Task 3);
  `FreshnessContext.from_settings(settings)`.
- Produces (OpenAPI schemas the frontend task uses): `FunderOut {slug, name, open_calls, included}`,
  `FundersOut {funders: FunderOut[]}`, `FundersIn {excluded: string[]}`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_api_profile_funders.py`:

```python
"""GET and PUT /api/profiles/{id}/funders: owner-only, refuses unknown slugs."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from grant_lab.auth.session_cookie import SessionSigner
from grant_lab.db.models import (
    Profile,
    ProfileExcludedSource,
    ProfileKind,
    ProfileViewer,
    RankingJob,
    User,
)
from tests.freshness_helpers import enqueue_job, make_call

PATH = "/api/profiles/{}/funders"


def _app(monkeypatch, pg_url, make_app):
    monkeypatch.setenv("DATABASE_URL", pg_url)
    monkeypatch.setenv("SESSION_SECRET", "test-secret-at-least-16-chars")
    monkeypatch.setenv("ALLOWED_EMAIL_DOMAINS", "umu.se")
    monkeypatch.setenv("APP_BASE_URL", "http://testserver")
    return make_app()


def _user(sf, email: str, *, admin: bool = False) -> int:
    with sf() as s:
        u = User(status="active", email=email, session_epoch=0, is_admin=admin)
        s.add(u)
        s.commit()
        return u.id


def _client(app, test_client_factory, uid: int):
    client = test_client_factory(app)
    signer: SessionSigner = app.state.session_signer
    client.cookies.set("session", signer.make(user_id=uid, session_epoch=0))
    return client


@pytest.fixture()
def world(pg_session_factory):
    """A private profile owned by `owner`, shared with `viewer`."""
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    viewer = _user(sf, "viewer@umu.se")
    stranger = _user(sf, "stranger@umu.se")
    admin = _user(sf, "admin@umu.se", admin=True)
    with sf() as s:
        p = Profile(
            name="P",
            kind=ProfileKind.ORGANIZATIONAL_UNIT,
            description="",
            structured={},
            created_by=owner,
            visibility="private",
        )
        s.add(p)
        s.flush()
        s.add(ProfileViewer(profile_id=p.id, user_id=viewer))
        s.commit()
        pid = p.id
    return {"owner": owner, "viewer": viewer, "stranger": stranger, "admin": admin, "pid": pid}


def test_the_owner_lists_funders_all_on(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory, world
):
    app = _app(monkeypatch, pg_url, make_app)
    r = _client(app, test_client_factory, world["owner"]).get(PATH.format(world["pid"]))
    assert r.status_code == 200, r.text
    assert [(f["slug"], f["included"]) for f in r.json()["funders"]] == [
        ("eu_portal", True),
        ("vinnova", True),
    ]


def test_the_owner_switches_one_off_and_its_queued_job_goes(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory, world
):
    with pg_session_factory() as s:
        v = make_call(s, source_slug="vinnova")
        job_id = enqueue_job(s, call_id=v.id, profile_id=world["pid"])
        s.commit()
    app = _app(monkeypatch, pg_url, make_app)
    client = _client(app, test_client_factory, world["owner"])

    r = client.put(PATH.format(world["pid"]), json={"excluded": ["vinnova"]})

    assert r.status_code == 200, r.text
    assert {f["slug"]: f["included"] for f in r.json()["funders"]} == {
        "eu_portal": True,
        "vinnova": False,
    }
    assert client.get(PATH.format(world["pid"])).json() == r.json()
    with pg_session_factory() as s:
        assert s.get(RankingJob, job_id) is None


def test_an_unknown_funder_is_refused_and_nothing_is_written(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory, world
):
    app = _app(monkeypatch, pg_url, make_app)
    r = _client(app, test_client_factory, world["owner"]).put(
        PATH.format(world["pid"]), json={"excluded": ["vinnova", "nope"]}
    )
    assert r.status_code == 400
    assert "unknown funder" in r.text
    with pg_session_factory() as s:
        assert s.scalars(select(ProfileExcludedSource)).all() == []


@pytest.mark.parametrize(("who", "status"), [("viewer", 403), ("stranger", 404), ("admin", 200)])
def test_only_the_owner_or_an_admin_may_read_or_set_funders(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory, world, who, status
):
    app = _app(monkeypatch, pg_url, make_app)
    client = _client(app, test_client_factory, world[who])
    assert client.get(PATH.format(world["pid"])).status_code == status
    assert client.put(PATH.format(world["pid"]), json={"excluded": []}).status_code == status
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd $W && uv run pytest tests/test_api_profile_funders.py -q`
Expected: the owner, unknown-funder and admin tests fail with 404 or 405 (no route). The viewer (403
expected) and stranger (404 expected) cases may already fail or pass by accident; they must all pass after
Step 3.

- [ ] **Step 3: Add the routes**

In `src/grant_lab/web/api/profiles.py`:

1. Add `import logging` and `from dataclasses import asdict` to the standard-library imports, and
   `from grant_lab.profiles.funders import UnknownFunderError, list_funders, set_excluded_sources` and
   `from grant_lab.ranking.freshness import FreshnessContext` to the `grant_lab` imports. After
   `router = APIRouter()`, add `_logger = logging.getLogger(__name__)`.
2. In the `_profile_for_edit` comment's route list, add these two lines after the
   `PUT  /profiles/{id}/visibility  set_profile_visibility` line, and change "SEVEN call sites" and
   "SIXTEEN routes" to "NINE call sites" and "EIGHTEEN routes", and "FIVE of those are reads" to "SIX of
   those are reads":

```
    #   GET  /profiles/{id}/funders     list_profile_funders        <- READ
    #   PUT  /profiles/{id}/funders     set_profile_funders
```

3. Directly after `set_profile_visibility`, add:

```python
class FunderOut(BaseModel):
    slug: str
    name: str
    open_calls: int = Field(description="Open calls from this funder right now.")
    included: bool = Field(description="This profile is matched against this funder's calls.")


class FundersOut(BaseModel):
    funders: list[FunderOut]


class FundersIn(BaseModel):
    excluded: list[str] = Field(
        max_length=100,
        description="Slugs of the funders to switch OFF. Every funder not listed is on.",
    )


@router.get("/profiles/{profile_id}/funders", response_model=FundersOut)
def list_profile_funders(
    request: Request,
    profile_id: int,
    user: User = Depends(get_current_user),  # noqa: B008
):
    sf = request.app.state.session_factory
    with sf() as session:
        _profile_for_edit(session, profile_id=profile_id, user=user)
        rows = list_funders(session, profile_id=profile_id)
    return FundersOut(funders=[FunderOut(**asdict(r)) for r in rows])


@router.put("/profiles/{profile_id}/funders", response_model=FundersOut)
def set_profile_funders(
    request: Request,
    profile_id: int,
    body: FundersIn,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """Per-user keys spec, Part 2 "Funder choice". `excluded` is the whole list
    of switched-off funders, not a delta."""
    sf = request.app.state.session_factory
    ctx = FreshnessContext.from_settings(request.app.state.settings)
    with sf() as session:
        _profile_for_edit(session, profile_id=profile_id, user=user)
        try:
            change = set_excluded_sources(
                session, profile_id=profile_id, slugs=body.excluded, ctx=ctx
            )
        except UnknownFunderError:
            raise HTTPException(status_code=400, detail="unknown funder") from None
        rows = list_funders(session, profile_id=profile_id)
        session.commit()
    _logger.info(
        "profile.funders_changed",
        extra={
            "event": "profile_funders_changed",
            "profile_id": profile_id,
            "switched_off": list(change.switched_off),
            "switched_on": list(change.switched_on),
            "dropped_jobs": change.dropped_jobs,
            "queued_jobs": change.queued_jobs,
        },
    )
    return FundersOut(funders=[FunderOut(**asdict(r)) for r in rows])
```

- [ ] **Step 4: Update the three architecture pins**

1. `tests/architecture/app_routes.txt`: add `/api/profiles/{profile_id}/funders` on its own line directly
   after `/api/profiles/{profile_id}`.
2. `tests/architecture/test_route_surface.py`: add the comment line
   `# 2026-12-04, per-user keys slice 2: 52 -> 53 (+/api/profiles/{profile_id}/funders).` under the
   slice 1 line, and set `_BASELINE_SIZE = 53`.
3. `tests/architecture/test_profile_access_single_source.py`: in the dict that already holds
   `"web/api/profiles.py::set_profile_visibility": "_profile_for_edit"`, add
   `"web/api/profiles.py::list_profile_funders": "_profile_for_edit"` and
   `"web/api/profiles.py::set_profile_funders": "_profile_for_edit"`; add both keys to
   `EXPECTED_DELEGATION_PINS` too. (The file pins every entry twice on purpose; change both places in this
   one diff.)

- [ ] **Step 5: Run the tests**

```bash
cd $W && uv run pytest tests/test_api_profile_funders.py tests/architecture tests/test_profile_access.py tests/test_api_key_never_leaks.py -n 4 --dist loadfile -q
```

Expected: all pass, 6 of them new (3 plain tests + 3 parametrized cases).

- [ ] **Step 6: Prove the owner gate bites**

Back up `src/grant_lab/web/api/profiles.py` with `cp`, delete the `_profile_for_edit(…)` line in
`set_profile_funders`, run
`cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_api_profile_funders.py -q; echo "exit=$?"`.
Expected: `exit=1` (the viewer and the stranger get 200). Restore with `cp`, confirm with `cmp`, rerun:
`exit=0`.

- [ ] **Step 7: Commit**

```bash
cd $W && uv run ruff check src tests && uv run ruff format src/grant_lab/web/api/profiles.py tests/test_api_profile_funders.py && uv run mypy
cd $W && git add src/grant_lab/web/api/profiles.py tests/architecture/app_routes.txt tests/architecture/test_route_surface.py tests/architecture/test_profile_access_single_source.py tests/test_api_profile_funders.py && git commit -m "feat(funders): owners read and set a profile's funders at /api/profiles/{id}/funders

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: The inbox, the archive and the digest hide switched-off funders

**Files:**
- Modify: `src/grant_lab/web/dashboard.py` (`_base_call_filters`)
- Modify: `src/grant_lab/digest/assemble.py` (`assemble_for_user`, the per-profile `excl_clause`)
- Test: `tests/test_funder_choice_read_surfaces.py`

**Interfaces:**
- Consumes: `switched_off_for` (Task 1), `set_excluded_sources` (Task 3).

`_base_call_filters` is the one filter definition shared by the list, its badges and the rail counts, so
one change there keeps all three in step.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_funder_choice_read_surfaces.py`:

```python
"""Spec Part 2 "Funder choice": the calls list hides a switched-off funder's calls
for that profile (inbox and archive); Saved keeps them; the digest skips them."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from grant_lab.db.models import CallDecision, CallRanking, Subscription
from grant_lab.digest.assemble import assemble_for_user
from grant_lab.profiles.funders import set_excluded_sources
from grant_lab.web.dashboard import build_dashboard_view, count_decision_views
from tests.freshness_helpers import ctx_for, make_call, make_profile


@pytest.fixture()
def session(pg_session_factory):
    with pg_session_factory() as s:
        yield s


def _ids(session, *, user_id: int, profile_id: int, view: str) -> set[int]:
    dash = build_dashboard_view(
        session,
        user_id=user_id,
        source=None,
        sort="newest",
        profile_id=profile_id,
        limit=50,
        page=1,
        show_closed=False,
        view=view,
    )
    return {call.id for call, _r, _n in dash.calls}


def _rank(session, call, profile, score: int = 80) -> None:
    session.add(
        CallRanking(
            call_id=call.id,
            profile_id=profile.id,
            aggregate_score=score,
            rationale="r",
            model="m",
            prompt_version="v2.0",
            ranked_at=datetime.now(UTC),
        )
    )
    session.flush()


def test_inbox_and_archive_hide_a_switched_off_funder_and_saved_keeps_it(session):
    p = make_profile(session)
    uid = p.created_by
    v = make_call(session, source_slug="vinnova")
    v_saved = make_call(session, source_slug="vinnova")
    e = make_call(session, source_slug="eu_portal")
    session.add(CallDecision(user_id=uid, profile_id=p.id, call_id=v_saved.id, state="saved"))
    session.flush()
    # Control first: before the switch the inbox shows both funders.
    assert _ids(session, user_id=uid, profile_id=p.id, view="inbox") == {v.id, e.id}

    set_excluded_sources(session, profile_id=p.id, slugs=["vinnova"], ctx=ctx_for())

    assert _ids(session, user_id=uid, profile_id=p.id, view="inbox") == {e.id}
    assert _ids(session, user_id=uid, profile_id=p.id, view="archive") == {e.id}
    assert _ids(session, user_id=uid, profile_id=p.id, view="saved") == {v_saved.id}
    counts = count_decision_views(session, user_id=uid, profile_id=p.id)
    assert counts["inbox"] == 1
    assert counts["saved"] == 1


def test_a_switch_on_one_profile_does_not_hide_calls_on_another(session):
    p1 = make_profile(session)
    p2 = make_profile(session)
    v = make_call(session, source_slug="vinnova")
    set_excluded_sources(session, profile_id=p1.id, slugs=["vinnova"], ctx=ctx_for())
    assert _ids(session, user_id=p2.created_by, profile_id=p2.id, view="inbox") == {v.id}


def test_the_digest_skips_a_switched_off_funder(session):
    p = make_profile(session)
    uid = p.created_by
    session.add(Subscription(user_id=uid, profile_id=p.id, digest_enabled=True))
    v = make_call(session, source_slug="vinnova")
    e = make_call(session, source_slug="eu_portal")
    _rank(session, v, p)
    _rank(session, e, p)
    now = datetime.now(UTC)
    # Control first: both calls are in the digest before the switch.
    before = assemble_for_user(session, user_id=uid, now=now)
    assert before is not None
    assert {x.call_id for x in before.sections[0].entries} == {v.id, e.id}

    set_excluded_sources(session, profile_id=p.id, slugs=["vinnova"], ctx=ctx_for())

    after = assemble_for_user(session, user_id=uid, now=now)
    assert after is not None
    assert {x.call_id for x in after.sections[0].entries} == {e.id}
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd $W && uv run pytest tests/test_funder_choice_read_surfaces.py -q`
Expected: the first and third tests fail after the switch (the Vinnova call is still listed and still in
the digest). The second test passes already; it guards against a filter that ignores the profile.

- [ ] **Step 3: Filter the inbox and the archive**

In `src/grant_lab/web/dashboard.py`, add `from grant_lab.profiles.funders import switched_off_for` to the
imports. In `_base_call_filters`, directly before `if source_id is not None:`, insert:

```python
    # Funder choice (per-user keys spec, Part 2): the inbox and the archive hide
    # calls from a source switched off for this profile. Saved and Hidden do
    # not: they list the user's own decisions, and a saved call must not vanish
    # because its funder was switched off later (the same reason as D1).
    if profile_id is not None and view in ("inbox", "archive"):
        filters.append(~switched_off_for(profile_id))
```

Add one sentence to the docstring: "A source switched off for the profile is hidden from inbox and
archive (profiles/funders.py)."

- [ ] **Step 4: Filter the digest**

In `src/grant_lab/digest/assemble.py`, add `and_` to the `from sqlalchemy import …` line and
`from grant_lab.profiles.funders import switched_off_for` to the imports. In `assemble_for_user`, directly
after the statement that builds `excl_clause`, add:

```python
        # Funder choice (per-user keys spec, Part 2): never mail a call from a
        # source this profile switched off.
        excl_clause = and_(excl_clause, ~switched_off_for(profile.id))
```

- [ ] **Step 5: Run the tests and the suites around them**

```bash
cd $W && uv run pytest tests/test_funder_choice_read_surfaces.py tests/test_dashboard_readmodel.py tests/test_digest_assemble.py tests/web tests/test_profile_access.py tests/architecture -n 4 --dist loadfile -q
```

Expected: all pass, 3 of them new. `tests/web/test_calls_list_query_count.py` must stay green; the new
predicate is a correlated `EXISTS` inside the same statement, not an extra query.

- [ ] **Step 6: Prove the Saved exemption is tested**

Back up `src/grant_lab/web/dashboard.py` with `cp`, change `view in ("inbox", "archive")` to `True`, run
`cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_funder_choice_read_surfaces.py -q; echo "exit=$?"`.
Expected: `exit=1`. Restore with `cp`, confirm with `cmp`, rerun: `exit=0`.

- [ ] **Step 7: Commit**

```bash
cd $W && uv run ruff check src tests && uv run ruff format src/grant_lab/web/dashboard.py src/grant_lab/digest/assemble.py tests/test_funder_choice_read_surfaces.py && uv run mypy
cd $W && git add src/grant_lab/web/dashboard.py src/grant_lab/digest/assemble.py tests/test_funder_choice_read_surfaces.py && git commit -m "feat(funders): the inbox, archive and digest hide calls from a switched-off funder; Saved keeps them

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: The "Funders to match" card

**Files:**
- Modify: `frontend/src/api/schema.gen.ts` (regenerated, never hand-edited)
- Modify: `frontend/src/api/profiles.ts`
- Create: `frontend/src/routes/ProfileFundersCard.tsx`
- Modify: `frontend/src/routes/ProfileDetail.tsx` (mount the card)
- Test: `frontend/src/routes/ProfileFundersCard.test.tsx`

**Interfaces:**
- Consumes: `GET`/`PUT /api/profiles/{profile_id}/funders`, schemas `FunderOut`, `FundersOut`, `FundersIn`
  (Task 4).
- Produces: `useProfileFunders(id)`, `useSetProfileFunders(id)`, `<ProfileFundersCard profileId />`.

- [ ] **Step 1: Regenerate the API types**

```bash
cd $W && . "$HOME/.nvm/nvm.sh" && nvm use 22 >/dev/null && EMBEDDING_MODEL=bge-m3 bash scripts/gen_openapi_types.sh && git diff --stat frontend/src/api/schema.gen.ts
```

Expected: `schema.gen.ts` gains the `/api/profiles/{profile_id}/funders` path and the three schemas.
(`EMBEDDING_MODEL=bge-m3` keeps a warning line out of stdout; see the script's own notes.)

- [ ] **Step 2: Write the failing test**

Create `frontend/src/routes/ProfileFundersCard.test.tsx`:

```tsx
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

const PATH = "/api/profiles/{profile_id}/funders";
const EU = { slug: "eu_portal", name: "EU Funding & Tenders Portal", open_calls: 442, included: true };
const VINNOVA = { slug: "vinnova", name: "Vinnova", open_calls: 1, included: true };

function renderCard(getResult: unknown, putResult?: unknown) {
  vi.spyOn(clientMod.api, "GET").mockResolvedValue(getResult as never);
  const put = vi
    .spyOn(clientMod.api, "PUT")
    .mockResolvedValue(
      (putResult ?? { data: { funders: [EU, { ...VINNOVA, included: false }] }, error: undefined }) as never,
    );
  render(
    <MantineProvider theme={theme} defaultColorScheme="dark">
      <QueryClientProvider client={new QueryClient()}>
        <ProfileFundersCard profileId={5} />
      </QueryClientProvider>
    </MantineProvider>,
  );
  return put;
}

it("lists every funder with its open calls, switched on", async () => {
  renderCard({ data: { funders: [EU, VINNOVA] }, error: undefined });
  expect(screen.getByText(/loading funders/i)).toBeInTheDocument();
  const eu = await screen.findByRole("checkbox", { name: /EU Funding & Tenders Portal \(442 open calls\)/ });
  expect(eu).toBeChecked();
  expect(screen.getByRole("checkbox", { name: /Vinnova \(1 open call\)/ })).toBeChecked();
});

it("switching one off sends the whole switched-off list", async () => {
  const put = renderCard({ data: { funders: [EU, VINNOVA] }, error: undefined });
  await userEvent.click(await screen.findByRole("checkbox", { name: /Vinnova/ }));
  await waitFor(() =>
    expect(put).toHaveBeenCalledWith(PATH, {
      params: { path: { profile_id: 5 } },
      body: { excluded: ["vinnova"] },
    }),
  );
  await waitFor(() => expect(screen.getByRole("checkbox", { name: /Vinnova/ })).not.toBeChecked());
});

it("switching one back on keeps the others as they were", async () => {
  const put = renderCard(
    { data: { funders: [{ ...EU, included: false }, { ...VINNOVA, included: false }] }, error: undefined },
    { data: { funders: [{ ...EU, included: false }, VINNOVA] }, error: undefined },
  );
  await userEvent.click(await screen.findByRole("checkbox", { name: /Vinnova/ }));
  await waitFor(() =>
    expect(put).toHaveBeenCalledWith(PATH, {
      params: { path: { profile_id: 5 } },
      body: { excluded: ["eu_portal"] },
    }),
  );
});

it("says so when the funders cannot be loaded", async () => {
  renderCard({ error: { error: { code: "server_error", message: "boom" } } });
  expect(await screen.findByRole("alert")).toHaveTextContent(/couldn't load the funders/i);
});

it("shows the server's refusal when a change is not saved", async () => {
  renderCard(
    { data: { funders: [EU, VINNOVA] }, error: undefined },
    { error: { error: { code: "bad_request", message: "unknown funder" } } },
  );
  await userEvent.click(await screen.findByRole("checkbox", { name: /Vinnova/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("unknown funder");
});
```

- [ ] **Step 3: Run it and see it fail**

Run: `cd $W && pnpm -C frontend exec vitest run src/routes/ProfileFundersCard.test.tsx`
Expected: fails to import `./ProfileFundersCard`.

- [ ] **Step 4: Add the hooks**

Append to `frontend/src/api/profiles.ts`:

```ts
export type ProfileFunder = components["schemas"]["FunderOut"];

export function useProfileFunders(id: number) {
  return useQuery({
    queryKey: ["profile-funders", id],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/profiles/{profile_id}/funders", { params: { path: { profile_id: id } } }),
      ),
    retry: false,
  });
}

export function useSetProfileFunders(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (excluded: string[]) =>
      unwrap(
        await api.PUT("/api/profiles/{profile_id}/funders", {
          params: { path: { profile_id: id } },
          body: { excluded },
        }),
      ),
    onSuccess: (data) => {
      qc.setQueryData(["profile-funders", id], data);
      // The profile's calls list changes with its funders.
      qc.invalidateQueries({ queryKey: ["calls"] });
    },
  });
}
```

- [ ] **Step 5: Add the card and mount it**

Create `frontend/src/routes/ProfileFundersCard.tsx`:

```tsx
import { Card, Checkbox, Stack, Text, Title } from "@mantine/core";

import { apiErrorMessage } from "../api/client";
import { useProfileFunders, useSetProfileFunders } from "../api/profiles";

function openCalls(n: number) {
  return `${n} open call${n === 1 ? "" : "s"}`;
}

/** "Funders to match" — the owner's funder switches for one profile.
 *
 *  Mounted only when the detail payload says `can_edit`, like the sharing card;
 *  the endpoints behind it answer 403 to anyone else. Each click sends the
 *  WHOLE switched-off list, not a delta, so two quick clicks cannot leave the
 *  server with a list neither click asked for. */
export function ProfileFundersCard({ profileId }: { profileId: number }) {
  const funders = useProfileFunders(profileId);
  const setFunders = useSetProfileFunders(profileId);
  const rows = funders.data?.funders ?? [];

  const toggle = (slug: string, on: boolean) => {
    const excluded = rows
      .filter((f) => (f.slug === slug ? !on : !f.included))
      .map((f) => f.slug);
    setFunders.mutate(excluded);
  };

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
              disabled={setFunders.isPending}
              onChange={(e) => toggle(f.slug, e.currentTarget.checked)}
            />
          ))}
        </Stack>
      )}
      {setFunders.isError && (
        <Text size="sm" c="red" role="alert" mt="xs">
          {apiErrorMessage(setFunders.error, "Couldn't save the funders. Please try again.")}
        </Text>
      )}
    </Card>
  );
}
```

In `frontend/src/routes/ProfileDetail.tsx`, add `import { ProfileFundersCard } from "./ProfileFundersCard";`
next to the `ProfileVisibilityCard` import, and mount it directly after the visibility card inside the
`{p.can_edit && <>…</>}` block:

```tsx
        <ProfileFundersCard profileId={p.id} />
```

- [ ] **Step 6: Run the frontend checks**

```bash
cd $W && pnpm -C frontend exec vitest run src/routes/ProfileFundersCard.test.tsx src/routes/ProfileDetail.test.tsx
cd $W && pnpm -C frontend exec tsc --noEmit -p . && pnpm -C frontend run lint
```

Expected: 5 new tests pass, the ProfileDetail tests still pass, `tsc` 0 errors, lint clean. If a
ProfileDetail test now fails because its `GET` mock answers every path with the profile payload, make that
mock answer `/api/profiles/{profile_id}/funders` with `{ data: { funders: [] }, error: undefined }`. Do not
weaken its assertions.

- [ ] **Step 7: Prove the "whole list" test bites**

Back up `frontend/src/routes/ProfileFundersCard.tsx` with `cp`, change the filter to
`.filter((f) => f.slug === slug && !on)` (a delta, not the whole list), run
`cd $W && pnpm -C frontend exec vitest run src/routes/ProfileFundersCard.test.tsx; echo "exit=$?"`.
Expected: `exit=1` (the switch-back-on test wants `["eu_portal"]`). Restore with `cp`, confirm with `cmp`,
rerun: `exit=0`.

- [ ] **Step 8: Commit**

```bash
cd $W && git add frontend/src/api/schema.gen.ts frontend/src/api/profiles.ts frontend/src/routes/ProfileFundersCard.tsx frontend/src/routes/ProfileFundersCard.test.tsx frontend/src/routes/ProfileDetail.tsx && git commit -m "feat(funders): a Funders to match card on the profile page lets the owner switch funders off and on

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

(Add `frontend/src/routes/ProfileDetail.test.tsx` to the `git add` only if Step 6 changed it.)

---

### Task 7: Whole-suite check and hand-back

**Files:** possibly `coverage-floors.json`, only if the floor script names a package without a floor.

- [ ] **Step 1: Full backend suite**

```bash
cd $W && uv run pytest -n 16 --dist loadfile -q 2>&1 | tail -3 ; echo "exit=${PIPESTATUS[0]}"
```

Expected: `exit=0`, `0 skipped`, `0 xfailed`, and the pass count = Task 0's count **+ 25** (Task 1: 4,
Task 2: 6, Task 3: 6, Task 4: 6, Task 5: 3). If the delta differs, count the new tests with
`uv run pytest --collect-only -q tests/test_profile_funders_rule.py tests/test_ranking_funder_choice.py tests/test_profile_funders_change.py tests/test_api_profile_funders.py tests/test_funder_choice_read_surfaces.py | tail -1`
and explain the difference; never adjust the number to fit.

- [ ] **Step 2: Types and lint**

```bash
cd $W && uv run mypy && uv run ruff check src tests
```

- [ ] **Step 3: Coverage floors** (README "Tests and checks")

```bash
cd $W && uv run pytest -n 16 --dist loadfile --cov --cov-report=json:coverage.json -q 2>&1 | tail -2
cd $W && uv run python scripts/check_coverage_floors.py --section backend --report coverage.json; echo "exit=$?"
cd $W && pnpm -C frontend run test:coverage >/dev/null && uv run python scripts/check_coverage_floors.py --section frontend --report frontend/coverage/coverage-summary.json; echo "exit=$?"
```

Expected: both `exit=0`. Never use `--update`: it rewrites every floor in a section from one local run,
and the README warns CI measures lower. If a floor fails, add tests for the uncovered lines it names.

- [ ] **Step 4: Hand back to the user**

Report in plain words: what was built, the test delta from Step 1, the frontend delta, the five mutation
results (Tasks 1–6), and the departures from the spec listed at the top of this plan. Do not merge, push or
deploy. The branch is `feat/per-user-keys-s2` in `.worktrees/per-user-keys-s2`.

## Spec coverage (self-review)

| Spec requirement (Part 2 "Funder choice", contract test 7) | Task |
|---|---|
| Profile stores switched-off sources; anything not listed is on | 1 |
| A new source is on for every profile | 1 (test), 2 |
| `enqueue_for_pair`, `bulk_enqueue_for_calls`, `reconcile_missing_rankings` skip excluded pairs | 2 |
| `backfill_profile` (profile edit, bootstrap, admin re-rank) skips excluded pairs | 2 |
| Switching off deletes that profile's pending jobs for the source | 3, 4 |
| A job already claimed is dropped | 2 (worker) |
| The calls list hides excluded sources' calls; rankings kept | 5 |
| Switching on queues the missing pairs (exactly) | 3 |
| Contract 12: funder state moves no fingerprint | 3 |
| Owner chooses (UI) | 4, 6 |
