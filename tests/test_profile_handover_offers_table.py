"""profile_handover_offers: one open offer per profile, never to yourself, and
`resolved_at` set exactly when the offer is closed (per-user keys slice 3)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from grant_lab.db.models import Profile, ProfileHandoverOffer, ProfileKind, User


def _world(sf) -> tuple[int, int, int, int]:
    """A profile owned by `a`, and two other users `b` and `c`."""
    with sf() as s:
        a = User(status="active", email="a@umu.se", session_epoch=0)
        b = User(status="active", email="b@umu.se", session_epoch=0)
        c = User(status="active", email="c@umu.se", session_epoch=0)
        s.add_all([a, b, c])
        s.flush()
        p = Profile(
            name="P",
            kind=ProfileKind.ORGANIZATIONAL_UNIT,
            description="",
            structured={},
            created_by=a.id,
            visibility="private",
        )
        s.add(p)
        s.commit()
        return p.id, a.id, b.id, c.id


def _add(sf, **kw) -> None:
    with sf() as s:
        s.add(ProfileHandoverOffer(**kw))
        s.commit()


def test_one_open_offer_per_profile(pg_session_factory):
    pid, a, b, c = _world(pg_session_factory)
    _add(pg_session_factory, profile_id=pid, from_user_id=a, to_user_id=b)
    with pytest.raises(IntegrityError):
        _add(pg_session_factory, profile_id=pid, from_user_id=a, to_user_id=c)


def test_closed_offers_do_not_block_a_new_one(pg_session_factory):
    pid, a, b, c = _world(pg_session_factory)
    now = datetime.now(UTC)
    for status in ("accepted", "declined", "withdrawn"):
        _add(
            pg_session_factory,
            profile_id=pid,
            from_user_id=a,
            to_user_id=b,
            status=status,
            resolved_at=now,
        )
    _add(pg_session_factory, profile_id=pid, from_user_id=a, to_user_id=c)
    with pg_session_factory() as s:
        assert s.scalar(select(func.count()).select_from(ProfileHandoverOffer)) == 4


def test_an_offer_to_yourself_is_refused(pg_session_factory):
    pid, a, _b, _c = _world(pg_session_factory)
    with pytest.raises(IntegrityError):
        _add(pg_session_factory, profile_id=pid, from_user_id=a, to_user_id=a)


@pytest.mark.parametrize(("status", "with_resolved_at"), [("open", True), ("declined", False)])
def test_resolved_at_is_set_exactly_when_the_offer_is_closed(
    pg_session_factory, status, with_resolved_at
):
    pid, a, b, _c = _world(pg_session_factory)
    with pytest.raises(IntegrityError):
        _add(
            pg_session_factory,
            profile_id=pid,
            from_user_id=a,
            to_user_id=b,
            status=status,
            resolved_at=datetime.now(UTC) if with_resolved_at else None,
        )


def test_an_unknown_status_is_refused(pg_session_factory):
    pid, a, b, _c = _world(pg_session_factory)
    with pytest.raises(IntegrityError):
        _add(
            pg_session_factory,
            profile_id=pid,
            from_user_id=a,
            to_user_id=b,
            status="pending",
            resolved_at=datetime.now(UTC),
        )
