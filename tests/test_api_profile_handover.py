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


def _set_default(sf, pid: int, *user_ids: int) -> None:
    """Point these users' default profile at `pid`, so a 'nothing moves' snapshot
    has something in `defaults` that a stray clear would visibly remove."""
    with sf() as s:
        for uid in user_ids:
            s.get(User, uid).default_profile_id = pid
        s.commit()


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
    _set_default(sf, pid, owner, bob)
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
    _set_default(sf, pid, owner, bob)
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


# --------------------------------------------------------------------------
# The recipient's side.
# --------------------------------------------------------------------------


def test_the_recipient_sees_the_offer_on_their_profiles_list(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "ana@umu.se", name="Ana")
    bob = _user(sf, "bob@umu.se")
    cat = _user(sf, "cat@umu.se")
    pid = _profile(sf, owner, name="Pathology AI")
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se")

    listed = client_for(bob).get("/api/profiles").json()
    assert listed["profiles"] == []  # still not readable: nothing moved
    [incoming] = listed["incoming_offers"]
    assert (incoming["id"], incoming["profile_id"], incoming["profile_name"]) == (
        offer_id,
        pid,
        "Pathology AI",
    )
    assert incoming["from_name"] == "Ana"
    assert client_for(cat).get("/api/profiles").json()["incoming_offers"] == []
    assert client_for(owner).get("/api/profiles").json()["incoming_offers"] == []

    client_for(owner).delete(OFFER.format(pid), params={"offer_id": offer_id})
    assert client_for(bob).get("/api/profiles").json()["incoming_offers"] == []


def test_accept_moves_ownership_and_closes_the_offer(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    bob = _user(sf, "bob@umu.se", name="Bob")
    pid = _profile(sf, owner)
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se")

    r = client_for(bob).post(ACCEPT.format(offer_id))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["profile_id"] == pid
    assert body["owner"] == {"user_id": bob, "name": "Bob", "email": "bob@umu.se"}
    assert body["outgoing_lost_read"] is True
    with sf() as s:
        assert s.get(Profile, pid).created_by == bob
        offer = s.get(ProfileHandoverOffer, offer_id)
        assert offer.status == "accepted"
        assert offer.resolved_at is not None
    # The new owner sees a clean Ownership card.
    assert client_for(bob).get(f"/api/profiles/{pid}").json()["offer"] is None


def test_accept_deletes_the_new_owners_viewer_row(pg_session_factory, client_for):
    """The owner never also holds a viewer row (db/models/profiles.py)."""
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    bob = _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)
    with sf() as s:
        s.add(ProfileViewer(profile_id=pid, user_id=bob))
        s.commit()
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se")

    assert client_for(bob).post(ACCEPT.format(offer_id)).status_code == 200
    with sf() as s:
        assert s.get(ProfileViewer, (pid, bob)) is None


def test_accept_subscribes_the_new_owner_and_keeps_the_old_owners_row(
    pg_session_factory, client_for
):
    """Deleting the old owner's row would destroy their digest_enabled choice
    beyond a re-share's ability to restore it (digest/assemble.py)."""
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    bob = _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)
    with sf() as s:
        s.add(Subscription(user_id=owner, profile_id=pid, digest_enabled=False))
        s.commit()
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se")

    assert client_for(bob).post(ACCEPT.format(offer_id)).status_code == 200
    with sf() as s:
        new_row = s.get(Subscription, (bob, pid))
        old_row = s.get(Subscription, (owner, pid))
        assert new_row is not None and new_row.digest_enabled is True
        assert old_row is not None and old_row.digest_enabled is False


def test_accept_when_the_recipient_is_already_subscribed_keeps_one_row(
    pg_session_factory, client_for
):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    bob = _user(sf, "bob@umu.se")
    pid = _profile(sf, owner, visibility="org")
    with sf() as s:
        s.add(Subscription(user_id=bob, profile_id=pid, digest_enabled=False))
        s.commit()
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se")

    assert client_for(bob).post(ACCEPT.format(offer_id)).status_code == 200
    with sf() as s:
        rows = list(
            s.scalars(
                select(Subscription).where(
                    Subscription.user_id == bob, Subscription.profile_id == pid
                )
            )
        )
        assert len(rows) == 1
        assert rows[0].digest_enabled is False


def test_keep_read_access_is_applied_when_the_offer_is_accepted(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    bob = _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)
    with sf() as s:
        s.get(User, owner).default_profile_id = pid
        s.commit()
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se", keep=True)
    with sf() as s:
        assert s.get(ProfileViewer, (pid, owner)) is None  # not before Accept

    r = client_for(bob).post(ACCEPT.format(offer_id))
    assert r.status_code == 200, r.text
    assert r.json()["outgoing_lost_read"] is False
    with sf() as s:
        assert s.get(ProfileViewer, (pid, owner)) is not None
        # Still readable, so the old owner's default is LEFT.
        assert s.get(User, owner).default_profile_id == pid


def test_a_now_unreadable_default_profile_id_is_cleared(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    bob = _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)
    with sf() as s:
        s.get(User, owner).default_profile_id = pid
        s.commit()
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se")

    assert client_for(bob).post(ACCEPT.format(offer_id)).json()["outgoing_lost_read"] is True
    with sf() as s:
        assert s.get(User, owner).default_profile_id is None


def test_a_default_pointing_at_a_different_profile_survives(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    bob = _user(sf, "bob@umu.se")
    pid = _profile(sf, owner, name="Given away")
    kept = _profile(sf, owner, name="Kept")
    with sf() as s:
        s.get(User, owner).default_profile_id = kept
        s.commit()
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se")

    assert client_for(bob).post(ACCEPT.format(offer_id)).json()["outgoing_lost_read"] is True
    with sf() as s:
        assert s.get(User, owner).default_profile_id == kept


def test_only_the_recipient_can_answer_an_offer(pg_session_factory, client_for):
    """One 404 for 'no such offer' and 'not yours', so offer ids are not an oracle."""
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    bob = _user(sf, "bob@umu.se")
    stranger = _user(sf, "stranger@umu.se")
    admin = _user(sf, "admin@umu.se", admin=True)
    pid = _profile(sf, owner)
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se")
    _set_default(sf, pid, owner, bob)
    before = _state(sf, pid)

    answers = [
        client_for(actor).post(path.format(oid))
        for actor in (owner, stranger, admin)
        for path in (ACCEPT, DECLINE)
        for oid in (offer_id, offer_id + 1000)
    ]
    assert {r.status_code for r in answers} == {404}
    assert {r.json()["error"]["message"] for r in answers} == {"offer not found"}
    assert _state(sf, pid) == before
    assert _open_offer_id(sf, pid) == offer_id


def test_decline_moves_nothing_and_the_sender_sees_declined(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    bob = _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se")
    _set_default(sf, pid, owner, bob)
    before = _state(sf, pid)

    r = client_for(bob).post(DECLINE.format(offer_id))
    assert r.status_code == 200, r.text
    assert r.json() == {"id": offer_id, "status": "declined"}
    assert _state(sf, pid) == before
    seen = client_for(owner).get(f"/api/profiles/{pid}").json()["offer"]
    assert (seen["status"], seen["to_email"]) == ("declined", "bob@umu.se")
    assert client_for(bob).get("/api/profiles").json()["incoming_offers"] == []


def test_a_closed_offer_cannot_be_answered(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    bob = _user(sf, "bob@umu.se")
    pid = _profile(sf, owner)

    withdrawn = _offer(sf, client_for, owner, pid, "bob@umu.se")
    client_for(owner).delete(OFFER.format(pid), params={"offer_id": withdrawn})
    declined = _offer(sf, client_for, owner, pid, "bob@umu.se")
    client_for(bob).post(DECLINE.format(declined))
    accepted = _offer(sf, client_for, owner, pid, "bob@umu.se")
    assert client_for(bob).post(ACCEPT.format(accepted)).status_code == 200

    for offer_id in (withdrawn, declined, accepted):
        for path in (ACCEPT, DECLINE):
            r = client_for(bob).post(path.format(offer_id))
            assert r.status_code == 409, (path, r.text)
            assert r.json()["error"]["message"] == "this offer is no longer open"


def test_the_detail_payload_says_whether_the_owner_would_lose_read(pg_session_factory, client_for):
    """Said BEFORE the act (D17), so the card can warn: true for a non-admin
    owner of a private, unshared profile; false for an admin owner."""
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    admin = _user(sf, "admin@umu.se", admin=True)
    pid_owner = _profile(sf, owner, name="A")
    pid_admin = _profile(sf, admin, name="B")

    assert client_for(owner).get(f"/api/profiles/{pid_owner}").json()["outgoing_lost_read"] is True
    assert client_for(admin).get(f"/api/profiles/{pid_admin}").json()["outgoing_lost_read"] is False


# --------------------------------------------------------------------------
# Renaming: the way out of a name clash at Accept (outside review 2026-12-07).
# --------------------------------------------------------------------------


def _rename(client, pid: int, name):
    """PUT the profile with a name and its level. The route replaces every
    field it is sent; the rest take its empty defaults, which is what these
    bare test profiles already hold. `name=None` leaves the key out."""
    body = {"level": "group"} if name is None else {"level": "group", "name": name}
    return client.put(f"/api/profiles/{pid}", json=body)


def _name(sf, pid: int) -> str:
    with sf() as s:
        return s.get(Profile, pid).name


def _error_message(r) -> str:
    return r.json()["error"]["message"]


def test_the_owner_renames_and_a_missing_name_keeps_it(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    pid = _profile(sf, owner, name="Old name")

    r = _rename(client_for(owner), pid, "  New name  ")
    assert r.status_code == 200, r.text
    assert _name(sf, pid) == "New name"

    assert _rename(client_for(owner), pid, None).status_code == 200
    assert _name(sf, pid) == "New name"


def test_a_rename_onto_another_active_name_of_the_owner_is_409(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    other = _user(sf, "other@umu.se")
    _profile(sf, owner, name="Taken")
    pid = _profile(sf, owner, name="Mine")
    _profile(sf, other, name="Someone else's")

    r = _rename(client_for(owner), pid, "Taken")
    assert r.status_code == 409, r.text
    assert _error_message(r) == "profile name already exists"
    assert _name(sf, pid) == "Mine"

    # Names are unique per OWNER (migration 0076), so another user's name is free.
    assert _rename(client_for(owner), pid, "Someone else's").status_code == 200


def test_a_blank_or_too_long_name_is_400(pg_session_factory, client_for):
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    pid = _profile(sf, owner, name="Mine")

    for bad in ("   ", "x" * 201):
        r = _rename(client_for(owner), pid, bad)
        assert r.status_code == 400, r.text
        assert _error_message(r) == "name must be 1 to 200 characters"
    assert _name(sf, pid) == "Mine"


def test_after_a_name_clash_the_recipient_renames_theirs_and_accepts_the_same_offer(
    pg_session_factory, client_for
):
    sf = pg_session_factory
    ana = _user(sf, "ana@umu.se")
    bob = _user(sf, "bob@umu.se")
    offered = _profile(sf, ana, name="Shared name")
    bobs_own = _profile(sf, bob, name="Shared name")
    offer_id = _offer(sf, client_for, ana, offered, "bob@umu.se")

    refused = client_for(bob).post(ACCEPT.format(offer_id))
    assert refused.status_code == 409, refused.text
    assert _error_message(refused) == (
        "You already own a profile with this name. Rename yours, then accept."
    )

    assert _rename(client_for(bob), bobs_own, "Shared name (mine)").status_code == 200
    r = client_for(bob).post(ACCEPT.format(offer_id))
    assert r.status_code == 200, r.text
    with sf() as s:
        assert s.get(Profile, offered).created_by == bob
        assert s.get(ProfileHandoverOffer, offer_id).status == "accepted"
    assert _name(sf, bobs_own) == "Shared name (mine)"


# --------------------------------------------------------------------------
# Final review F1: an UNCHANGED name on save must not rename, re-rate or clash.
# The Edit page always sends `name`; create stores names as typed.
# --------------------------------------------------------------------------

_REFRESH = "grant_lab.web.api.profiles.post_edit.refresh_and_backfill_in_background"


def test_an_unchanged_name_with_trailing_space_is_kept_and_schedules_nothing(
    pg_session_factory, client_for
):
    from unittest.mock import patch

    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    pid = _profile(sf, owner, name="Solo ")
    with patch(_REFRESH):  # first PUT normalizes the other fields
        assert _rename(client_for(owner), pid, "Solo ").status_code == 200
    with patch(_REFRESH) as task:
        r = _rename(client_for(owner), pid, "Solo ")
    assert r.status_code == 200, r.text
    assert _name(sf, pid) == "Solo "
    assert not task.called, "an unchanged name re-rated the profile"


def test_saving_the_trailing_space_twin_unchanged_is_not_a_clash(pg_session_factory, client_for):
    from unittest.mock import patch

    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    _profile(sf, owner, name="Pathology AI")
    twin = _profile(sf, owner, name="Pathology AI ")
    with patch(_REFRESH):
        r = _rename(client_for(owner), twin, "Pathology AI ")
    assert r.status_code == 200, r.text
    assert _name(sf, twin) == "Pathology AI "


def test_a_real_rename_schedules_the_refresh(pg_session_factory, client_for):
    from unittest.mock import patch

    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    pid = _profile(sf, owner, name="Old")
    with patch(_REFRESH):
        assert _rename(client_for(owner), pid, "Old").status_code == 200
    with patch(_REFRESH) as task:
        r = _rename(client_for(owner), pid, "New")
    assert r.status_code == 200, r.text
    assert _name(sf, pid) == "New"
    assert task.called, "a real rename changes the fingerprint and must re-rate"
