"""Handing a profile over: an offer the recipient accepts or declines.

Per-user keys spec, Part 3 "Handing a profile over", and the ownership half of
contract test 3 ("an offer moves nothing"). The owner's routes are
POST/DELETE /api/profiles/{id}/offer; the recipient's are
POST /api/profile-offers/{id}/accept and .../decline.

Refusals are asserted by BODY, not only by status: a missing route also answers
404, so a status-only assertion is green before the route exists.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from grant_lab.auth.session_cookie import SessionSigner
from grant_lab.db.models import (
    Profile,
    ProfileHandoverOffer,
    ProfileKind,
    ProfileViewer,
    Subscription,
    User,
)

OFFER = "/api/profiles/{}/offer"
ACCEPT = "/api/profile-offers/{}/accept"
DECLINE = "/api/profile-offers/{}/decline"


@pytest.fixture()
def app(monkeypatch, pg_url, make_app):
    monkeypatch.setenv("DATABASE_URL", pg_url)
    monkeypatch.setenv("SESSION_SECRET", "test-secret-at-least-16-chars")
    monkeypatch.setenv("ALLOWED_EMAIL_DOMAINS", "umu.se")
    monkeypatch.setenv("APP_BASE_URL", "http://testserver")
    return make_app()


@pytest.fixture()
def client_for(app, test_client_factory):
    def make(uid: int):
        client = test_client_factory(app)
        signer: SessionSigner = app.state.session_signer
        client.cookies.set("session", signer.make(user_id=uid, session_epoch=0))
        return client

    return make


def _user(sf, email: str, *, admin: bool = False, status: str = "active", name=None) -> int:
    with sf() as s:
        u = User(status=status, email=email, name=name, session_epoch=0, is_admin=admin)
        s.add(u)
        s.commit()
        return u.id


def _profile(sf, owner_id: int, *, name: str = "P", visibility: str = "private") -> int:
    with sf() as s:
        p = Profile(
            name=name,
            kind=ProfileKind.ORGANIZATIONAL_UNIT,
            level="group",
            description="",
            structured={},
            created_by=owner_id,
            visibility=visibility,
        )
        s.add(p)
        s.commit()
        return p.id


def _open_offer_id(sf, pid: int) -> int | None:
    with sf() as s:
        return s.scalar(
            select(ProfileHandoverOffer.id).where(
                ProfileHandoverOffer.profile_id == pid, ProfileHandoverOffer.status == "open"
            )
        )


def _offer(sf, client_for, actor_id: int, pid: int, email: str, *, keep: bool = False) -> int:
    """Offer `pid` to `email` as `actor_id`; return the open offer's id.

    Read from the table AND checked against the response, so a response id
    that named the wrong row fails here."""
    r = client_for(actor_id).post(
        OFFER.format(pid), json={"email": email, "keep_read_access": keep}
    )
    assert r.status_code == 200, r.text
    offer_id = _open_offer_id(sf, pid)
    assert offer_id is not None
    assert r.json()["id"] == offer_id
    return offer_id


def _state(sf, pid: int) -> dict:
    """Everything an offer must NOT change."""
    with sf() as s:
        return {
            "owner": s.get(Profile, pid).created_by,
            "viewers": sorted(
                s.scalars(select(ProfileViewer.user_id).where(ProfileViewer.profile_id == pid))
            ),
            "subscribers": sorted(
                s.scalars(select(Subscription.user_id).where(Subscription.profile_id == pid))
            ),
            "defaults": sorted(s.scalars(select(User.id).where(User.default_profile_id == pid))),
        }


def test_an_offer_changes_nothing_about_the_profile(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    bob = _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)
    before = _state(sf, pid)

    r = client_for(owner).post(OFFER.format(pid), json={"email": "Bob@umu.se "})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "open"
    assert r.json()["to_email"] == "bob@umu.se"

    assert _state(sf, pid) == before
    with sf() as s:
        offer = s.scalars(select(ProfileHandoverOffer)).one()
        assert (offer.from_user_id, offer.to_user_id, offer.offered_by_user_id) == (
            owner,
            bob,
            owner,
        )
        assert (offer.status, offer.resolved_at, offer.keep_read_access) == ("open", None, False)


def test_an_admin_can_offer_a_profile_they_do_not_own(pg_session_factory, client_for):
    """The owner may no longer be able to log in; an admin offers for them. The
    sender of record is still the OWNER: they keep paying until Accept."""
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    admin = _user(sf, "admin@umu.se", admin=True)
    bob = _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)

    r = client_for(admin).post(OFFER.format(pid), json={"email": "bob@umu.se"})
    assert r.status_code == 200, r.text
    with sf() as s:
        offer = s.scalars(select(ProfileHandoverOffer)).one()
        assert (offer.from_user_id, offer.to_user_id, offer.offered_by_user_id) == (
            owner,
            bob,
            admin,
        )
        assert s.get(Profile, pid).created_by == owner


def test_a_stranger_gets_404_not_403(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    stranger = _user(sf, "stranger@umu.se")
    _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)

    r = client_for(stranger).post(OFFER.format(pid), json={"email": "bob@umu.se"})
    assert r.status_code == 404, r.text
    assert r.json()["error"]["message"] == "profile not found"
    assert _open_offer_id(sf, pid) is None


def test_a_reader_who_cannot_edit_gets_403(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    reader = _user(sf, "reader@umu.se")
    _user(sf, "bob@umu.se")
    pid = _profile(sf, owner, visibility="org")

    r = client_for(reader).post(OFFER.format(pid), json={"email": "bob@umu.se"})
    assert r.status_code == 403, r.text
    assert _open_offer_id(sf, pid) is None


def test_unknown_inactive_and_current_owner_recipients_get_the_SAME_400(
    pg_session_factory, client_for
):
    """One generic refusal, byte for byte: this route is not a directory of who
    has an account. The current owner is refused the same way (an offer to
    yourself has no meaning)."""
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    _user(sf, "gone@umu.se", status="disabled")
    pid = _profile(sf, owner)
    client = client_for(owner)

    bodies = [
        client.post(OFFER.format(pid), json={"email": email})
        for email in ("gone@umu.se", "nobody-at-all@umu.se", "owner@umu.se", "")
    ]
    assert [r.status_code for r in bodies] == [400, 400, 400, 400]
    assert {r.content for r in bodies} == {bodies[0].content}
    assert bodies[0].json() == {
        "error": {"code": "bad_request", "message": "could not offer profile"}
    }
    assert _open_offer_id(sf, pid) is None


def test_a_second_open_offer_is_refused(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    _user(sf, "bob@umu.se")
    _user(sf, "cat@umu.se")
    pid = _profile(sf, owner)
    first = _offer(sf, client_for, owner, pid, "bob@umu.se")

    r = client_for(owner).post(OFFER.format(pid), json={"email": "cat@umu.se"})
    assert r.status_code == 409, r.text
    assert r.json()["error"]["message"] == "this profile already has an open offer"
    assert _open_offer_id(sf, pid) == first


def test_the_owner_or_an_admin_can_withdraw_and_the_recipient_cannot(
    pg_session_factory, client_for
):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    admin = _user(sf, "admin@umu.se", admin=True)
    bob = _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)
    before = _state(sf, pid)

    # The recipient cannot read a private profile they do not own yet: 404.
    first = _offer(sf, client_for, owner, pid, "bob@umu.se")
    r = client_for(bob).delete(OFFER.format(pid), params={"offer_id": first})
    assert r.status_code == 404, r.text
    assert _open_offer_id(sf, pid) == first

    for actor in (owner, admin):
        offer_id = _open_offer_id(sf, pid) or _offer(sf, client_for, owner, pid, "bob@umu.se")
        r = client_for(actor).delete(OFFER.format(pid), params={"offer_id": offer_id})
        assert r.status_code == 200, r.text
        assert (r.json()["id"], r.json()["status"]) == (offer_id, "withdrawn")
        assert r.json()["to_email"] == "bob@umu.se"
        with sf() as s:
            offer = s.get(ProfileHandoverOffer, offer_id)
            assert offer.status == "withdrawn"
            assert offer.resolved_at is not None
    assert _state(sf, pid) == before


def test_withdrawing_an_offer_that_is_not_open_is_refused(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)
    other = _profile(sf, owner, name="Other")
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se")
    c = client_for(owner)
    assert c.delete(OFFER.format(pid), params={"offer_id": offer_id}).status_code == 200

    again = c.delete(OFFER.format(pid), params={"offer_id": offer_id})
    assert again.status_code == 409, again.text
    assert again.json()["error"]["message"] == "this offer is no longer open"

    # An id from ANOTHER profile is not this profile's offer, even for its owner.
    wrong = c.delete(OFFER.format(other), params={"offer_id": offer_id})
    assert wrong.status_code == 404, wrong.text
    assert wrong.json()["error"]["message"] == "offer not found"


def test_a_stale_withdraw_does_not_take_back_the_next_offer(pg_session_factory, client_for):
    """Outside review 2026-12-07. One tab withdraws Bob's offer and offers the
    profile to Cat. A second tab still shows Bob's offer and clicks Withdraw.
    That click names Bob's offer, so it must not take back Cat's."""
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    _user(sf, "bob@umu.se")
    _user(sf, "cat@umu.se")
    pid = _profile(sf, owner)
    c = client_for(owner)
    to_bob = _offer(sf, client_for, owner, pid, "bob@umu.se")
    assert c.delete(OFFER.format(pid), params={"offer_id": to_bob}).status_code == 200
    to_cat = _offer(sf, client_for, owner, pid, "cat@umu.se")

    stale = c.delete(OFFER.format(pid), params={"offer_id": to_bob})
    assert stale.status_code == 409, stale.text
    assert _open_offer_id(sf, pid) == to_cat


def test_only_someone_who_can_edit_sees_the_offer(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    viewer = _user(sf, "viewer@umu.se")
    _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)
    with sf() as s:
        s.add(ProfileViewer(profile_id=pid, user_id=viewer))
        s.commit()

    assert client_for(owner).get(f"/api/profiles/{pid}").json()["offer"] is None
    _offer(sf, client_for, owner, pid, "bob@umu.se")

    mine = client_for(owner).get(f"/api/profiles/{pid}").json()["offer"]
    assert (mine["status"], mine["to_email"]) == ("open", "bob@umu.se")
    assert client_for(viewer).get(f"/api/profiles/{pid}").json()["offer"] is None

    client_for(owner).delete(OFFER.format(pid), params={"offer_id": mine["id"]})
    after = client_for(owner).get(f"/api/profiles/{pid}").json()["offer"]
    assert (after["status"], after["to_email"]) == ("withdrawn", "bob@umu.se")
