"""Spec Part 2 "Funder choice": the calls list hides a switched-off funder's calls
for that profile (inbox and archive); Saved keeps them; the scoring banner and
the digest skip them."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from grant_lab.db.models import (
    CallDecision,
    CallRanking,
    RankingJob,
    RankingJobStatus,
    Subscription,
)
from grant_lab.digest.assemble import assemble_for_user
from grant_lab.profiles.funders import set_funder_included
from grant_lab.web.dashboard import build_dashboard_view, count_decision_views
from tests.freshness_helpers import ctx_for, enqueue_job, make_call, make_profile


@pytest.fixture()
def session(pg_session_factory):
    with pg_session_factory() as s:
        yield s


def _switch_off(session, profile, slug: str) -> None:
    set_funder_included(session, profile_id=profile.id, slug=slug, included=False, ctx=ctx_for())


def _dash(session, *, user_id: int, profile_id: int, view: str = "inbox"):
    return build_dashboard_view(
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


def _ids(session, *, user_id: int, profile_id: int, view: str) -> set[int]:
    dash = _dash(session, user_id=user_id, profile_id=profile_id, view=view)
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

    _switch_off(session, p, "vinnova")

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
    _switch_off(session, p1, "vinnova")
    assert _ids(session, user_id=p2.created_by, profile_id=p2.id, view="inbox") == {v.id}


def test_the_scoring_banner_does_not_count_a_switched_off_funder(session):
    """Plan review 2026-12-04: an empty inbox must not say "Scoring 1 call" or
    "1 call couldn't be scored" about calls it hides."""
    p = make_profile(session)
    uid = p.created_by
    v_failed = make_call(session, source_slug="vinnova")
    v_running = make_call(session, source_slug="vinnova")
    failed = session.get(RankingJob, enqueue_job(session, call_id=v_failed.id, profile_id=p.id))
    failed.status = RankingJobStatus.FAILED
    running = session.get(RankingJob, enqueue_job(session, call_id=v_running.id, profile_id=p.id))
    running.status = RankingJobStatus.RUNNING
    session.flush()
    # Control first: before the switch the banner counts both.
    assert _dash(session, user_id=uid, profile_id=p.id).ranking == {"pending": 1, "failed": 1}

    _switch_off(session, p, "vinnova")

    assert _dash(session, user_id=uid, profile_id=p.id).ranking == {"pending": 0, "failed": 0}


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

    _switch_off(session, p, "vinnova")

    after = assemble_for_user(session, user_id=uid, now=now)
    assert after is not None
    assert {x.call_id for x in after.sections[0].entries} == {e.id}
