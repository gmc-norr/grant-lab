"""Switching a funder back on never waits on a job the worker is rating.

The worker keeps an uncommitted update on its RUNNING job row for the whole
rating (ranking/worker.py::touch_running_job). The switch-on route holds the
profile row FOR UPDATE (web/api/profiles.py::_profile_for_edit) while
ranking/freshness.py::enqueue_stale_pairs inserts the missing pairs. If that
INSERT offers the running pair to ON CONFLICT, Postgres makes it wait on the
worker's transaction; when the worker then writes its CallRanking, the FK
check needs FOR KEY SHARE on the same profile row, and the two deadlock
(final whole-branch review, finding 1). profiles/funders.py::set_funder_included
now leaves a call with an active job out of the call ids it hands to
enqueue_stale_pairs, by a plain read that never waits.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text

from grant_lab.db.models import Profile, RankingJob, RankingJobStatus
from grant_lab.profiles.funders import FunderChange, set_funder_included
from tests.freshness_helpers import ctx_for, enqueue_job, make_call, make_profile


@pytest.fixture()
def session(pg_session_factory):
    with pg_session_factory() as s:
        yield s


def test_switching_on_skips_a_running_pair_without_waiting_on_the_worker(
    session, pg_session_factory
):
    ctx = ctx_for()
    p = make_profile(session)
    in_flight = make_call(session, source_slug="vinnova")
    missing = make_call(session, source_slug="vinnova")
    job_id = enqueue_job(session, call_id=in_flight.id, profile_id=p.id)
    session.get(RankingJob, job_id).status = RankingJobStatus.RUNNING
    set_funder_included(session, profile_id=p.id, slug="vinnova", included=False, ctx=ctx)
    session.commit()

    worker = pg_session_factory()
    try:
        # What touch_running_job does: an update on the RUNNING row, held
        # uncommitted for the whole rating.
        worker.execute(
            text("UPDATE ranking_jobs SET updated_at = now() WHERE id = :id"), {"id": job_id}
        )

        session.execute(text("SET LOCAL lock_timeout = '2s'"))
        # The route holds the profile row lock while it switches.
        session.execute(select(Profile.id).where(Profile.id == p.id).with_for_update())
        change = set_funder_included(
            session, profile_id=p.id, slug="vinnova", included=True, ctx=ctx
        )
        session.commit()
    finally:
        worker.rollback()
        worker.close()

    # The running pair is left to the worker; only the missing pair is queued.
    assert change == FunderChange(changed=True, dropped_jobs=0, queued_jobs=1)
    active = session.execute(
        select(RankingJob.call_id, func.count())
        .where(
            RankingJob.profile_id == p.id,
            RankingJob.status.in_([RankingJobStatus.PENDING, RankingJobStatus.RUNNING]),
        )
        .group_by(RankingJob.call_id)
    ).all()
    assert dict(active) == {in_flight.id: 1, missing.id: 1}
