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
