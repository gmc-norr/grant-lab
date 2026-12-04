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
