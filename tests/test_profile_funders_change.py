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
    set_funder_included,
)
from tests.freshness_helpers import ctx_for, enqueue_job, make_call, make_profile

PAST = datetime(2020, 1, 1, tzinfo=UTC)
EU_NAME = "EU Funding & Tenders Portal"


@pytest.fixture()
def session(pg_session_factory):
    with pg_session_factory() as s:
        yield s


def _set(session, profile, slug: str, included: bool, ctx=None) -> FunderChange:
    return set_funder_included(
        session, profile_id=profile.id, slug=slug, included=included, ctx=ctx or ctx_for()
    )


def _jobs(session) -> set[tuple[int, int, str]]:
    return {
        (j.call_id, j.profile_id, j.status) for j in session.execute(select(RankingJob)).scalars()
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
        FunderRow(slug="eu_portal", name=EU_NAME, open_calls=1, included=True),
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

    change = _set(session, p1, "vinnova", False)

    assert change == FunderChange(changed=True, dropped_jobs=1, queued_jobs=0)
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
    _set(session, p1, "vinnova", False, ctx)
    v_rated = make_call(session, source_slug="vinnova")
    v_missing = make_call(session, source_slug="vinnova")
    make_call(session, source_slug="vinnova", deadline=PAST)
    make_call(session, source_slug="eu_portal")
    _current_ranking(session, v_rated, p1, ctx)

    change = _set(session, p1, "vinnova", True, ctx)

    assert change == FunderChange(changed=True, dropped_jobs=0, queued_jobs=1)
    # Not the rated pair (its ranking is current), not the closed call, not the
    # EU call (never switched off), and nothing for p2.
    assert _jobs(session) == {(v_missing.id, p1.id, "pending")}
    assert p2.id not in {pid for _c, pid, _s in _jobs(session)}


def test_the_same_change_twice_changes_nothing(session):
    p = make_profile(session)
    no_change = FunderChange(changed=False, dropped_jobs=0, queued_jobs=0)
    assert _set(session, p, "vinnova", True) == no_change
    _set(session, p, "vinnova", False)
    assert _set(session, p, "vinnova", False) == no_change
    assert session.scalars(select(ProfileExcludedSource)).all() != []


def test_an_unknown_slug_is_refused_and_nothing_is_written(session):
    p = make_profile(session)
    with pytest.raises(UnknownFunderError) as err:
        _set(session, p, "nope", False)
    assert err.value.slug == "nope"
    assert session.scalars(select(ProfileExcludedSource)).all() == []


def test_switching_moves_no_fingerprint_and_not_updated_at(session, pg_session_factory):
    """Spec contract test 12: funder state is not hashed, and profiles.updated_at
    (read by the freshness rule's legacy arm) does not move."""
    p = make_profile(session)
    session.commit()
    with pg_session_factory() as before:
        prof = before.get(Profile, p.id)
        fp_before, updated_before = rank_fingerprint(prof), prof.updated_at

    _set(session, p, "vinnova", False)
    session.commit()
    _set(session, p, "vinnova", True)
    session.commit()

    with pg_session_factory() as after:
        prof = after.get(Profile, p.id)
        assert rank_fingerprint(prof) == fp_before
        assert prof.updated_at == updated_before
