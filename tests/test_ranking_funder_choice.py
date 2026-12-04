"""Spec contract test 7 (queueing half): a switched-off source queues nothing for
that profile through every queueing path, and the worker sends no PAID model
request for it. The worker skips the pair at the start of a job and again right
before the paid call; a FREE local rating already in flight when the funder is
switched off can still be written."""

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


class _Sonnet:
    """Stands in for the paid remote client and records every request."""

    model = "claude-sonnet-5-5"

    def __init__(self) -> None:
        self.requests: list[dict] = []

    def chat(self, **kw):
        self.requests.append(kw)
        return ollama_clean().chat(messages=kw["messages"], response_format={"type": "json_object"})


class _LocalWhileTheOwnerClicks:
    """The local rater. With click=True the owner switches Vinnova off in
    another session, committed, while the local rating is still running."""

    def __init__(self, sf, profile_id: int, *, click: bool) -> None:
        self._inner = ollama_clean()
        self.model = self._inner.model
        self._sf, self._profile_id, self._click = sf, profile_id, click

    def chat(self, **kw):
        if self._click:
            with self._sf() as other:
                _switch_off(other, self._profile_id, "vinnova")
                other.commit()
        return self._inner.chat(**kw)


@pytest.mark.parametrize("click", [False, True])
def test_no_paid_request_goes_out_after_a_switch_that_lands_mid_rating(
    session, pg_session_factory, click
):
    """click=False is the control: the same pair DOES reach the paid model,
    which proves this drain escalates at all. click=True: the switch commits
    after the job-start check passed, so only the check right before the paid
    request can stop it."""
    p = make_profile(session)
    v = make_call(session, source_slug="vinnova")
    job_id = enqueue_job(session, call_id=v.id, profile_id=p.id)
    session.commit()
    sonnet = _Sonnet()

    drain_queue(
        session_factory=pg_session_factory,
        client=_LocalWhileTheOwnerClicks(pg_session_factory, p.id, click=click),
        remote_client=sonnet,
        embedding_threshold=0.0,
        escalation_min_score=0,
        batch_size=5,
    )

    with pg_session_factory() as fresh:
        job = fresh.get(RankingJob, job_id)
        ranking = fresh.get(CallRanking, (v.id, p.id))
    assert len(sonnet.requests) == (0 if click else 1)
    assert job.status == RankingJobStatus.DONE
    assert (ranking is None) is click
