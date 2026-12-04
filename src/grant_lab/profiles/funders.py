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


@dataclass(frozen=True)
class FunderRow:
    slug: str
    name: str
    open_calls: int
    included: bool


@dataclass(frozen=True)
class FunderChange:
    changed: bool
    dropped_jobs: int
    queued_jobs: int


_NO_CHANGE = FunderChange(changed=False, dropped_jobs=0, queued_jobs=0)


class UnknownFunderError(LookupError):
    def __init__(self, slug: str) -> None:
        super().__init__("unknown funder")
        self.slug = slug


def _open() -> ColumnElement[bool]:
    return or_(Call.deadline.is_(None), Call.deadline > func.now())


def list_funders(session: Session, *, profile_id: int) -> list[FunderRow]:
    """Every source, with its open-call count and whether this profile uses it."""
    off = set(
        session.scalars(
            select(ProfileExcludedSource.source_id).where(
                ProfileExcludedSource.profile_id == profile_id
            )
        )
    )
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


def set_funder_included(
    session: Session, *, profile_id: int, slug: str, included: bool, ctx: FreshnessContext
) -> FunderChange:
    """Switch ONE funder on or off for one profile. Does not commit.

    One funder per call, never the whole list: two browser tabs that each
    switch a different funder must not undo each other. The caller holds the
    profile row lock (web/api/profiles.py::_profile_for_edit), so two changes
    to one profile run one after the other.

    Switching off deletes this profile's PENDING jobs for the source. That is
    tidiness, not the guarantee: a job already claimed, or one that an
    overlapping enqueue inserts a moment later, is skipped by the worker
    (ranking/worker.py), which checks the switch at the start of a job and
    again right before the paid model call. Switching on queues this profile's
    stale pairs for the source's open calls through the nightly repair's
    freshness rule, so a pair whose ranking is still current is not rated
    again. Rankings are never deleted.
    """
    source_id = session.scalar(select(Source.id).where(Source.slug == slug))
    if source_id is None:
        raise UnknownFunderError(slug)
    row = session.get(ProfileExcludedSource, (profile_id, source_id))

    if included:
        if row is None:
            return _NO_CHANGE
        session.delete(row)
        session.flush()
        # Leave out calls that already have an active job for this profile
        # (the status set of uq_ranking_jobs_active_pair). The worker holds an
        # uncommitted update on its RUNNING row for the whole rating; offering
        # that pair to enqueue_stale_pairs' ON CONFLICT would wait on the
        # worker while we hold the profile row lock (_profile_for_edit), and
        # the worker's CallRanking FK check needs that same row: a deadlock.
        # This plain read sees the committed RUNNING row without waiting.
        # Only this path filters: ingest and the nightly reconcile hold no
        # profile lock, and their wait re-queues a pair whose in-flight
        # rating read stale inputs.
        has_active_job = exists().where(
            RankingJob.call_id == Call.id,
            RankingJob.profile_id == profile_id,
            RankingJob.status.in_([RankingJobStatus.PENDING, RankingJobStatus.RUNNING]),
        )
        call_ids = list(
            session.scalars(
                select(Call.id).where(Call.source_id == source_id, _open(), ~has_active_job)
            )
        )
        queued = enqueue_stale_pairs(session, ctx=ctx, call_ids=call_ids, profile_ids=[profile_id])
        return FunderChange(changed=True, dropped_jobs=0, queued_jobs=queued)

    if row is not None:
        return _NO_CHANGE
    session.add(ProfileExcludedSource(profile_id=profile_id, source_id=source_id))
    session.flush()
    result = session.execute(
        delete(RankingJob)
        .where(
            RankingJob.profile_id == profile_id,
            RankingJob.status == RankingJobStatus.PENDING,
            RankingJob.call_id.in_(select(Call.id).where(Call.source_id == source_id)),
        )
        .execution_options(synchronize_session=False)
    )
    dropped = cast("CursorResult[Any]", result).rowcount or 0
    return FunderChange(changed=True, dropped_jobs=dropped, queued_jobs=0)
