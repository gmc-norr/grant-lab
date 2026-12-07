"""Creating a profile by hand: no bootstrap job, so it is editable at once,
and it needs no Anthropic key (per-user keys spec, Part 3 "No key yet",
contract test 10). Drafting from publications stays the default."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from grant_lab.auth.session_cookie import SessionSigner
from grant_lab.db.models import (
    Profile,
    ProfileBootstrapJob,
    Subscription,
    User,
    UserApiKey,
)
from grant_lab.profiles import post_edit
from grant_lab.profiles.create import create_profile_by_hand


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


@pytest.fixture()
def backfills(monkeypatch):
    """Record, never run, the post-save matching work a create schedules."""
    calls: list[dict] = []
    monkeypatch.setattr(
        post_edit, "refresh_and_backfill_in_background", lambda **kw: calls.append(kw)
    )
    return calls


def _user(sf, email: str) -> int:
    with sf() as s:
        u = User(status="active", email=email, session_epoch=0)
        s.add(u)
        s.commit()
        return u.id


def _jobs(sf, pid: int) -> int:
    with sf() as s:
        return s.scalar(
            select(func.count())
            .select_from(ProfileBootstrapJob)
            .where(ProfileBootstrapJob.profile_id == pid)
        )


def test_by_hand_makes_no_bootstrap_job_and_subscribes_the_owner(pg_session_factory):
    sf = pg_session_factory
    uid = _user(sf, "hand@umu.se")
    with sf() as s:
        p = create_profile_by_hand(
            session=s,
            owner_id=uid,
            name="Hand",
            kind="organizational_unit",
            level=None,
            structured={"areas": ["imaging"]},
            description="We study imaging.",
        )
        s.commit()
        pid = p.id
    with sf() as s:
        row = s.get(Profile, pid)
        assert (row.description, row.visibility, row.created_by) == (
            "We study imaging.",
            "private",
            uid,
        )
        assert s.get(Subscription, (uid, pid)) is not None
        assert s.get(User, uid).default_profile_id == pid
    assert _jobs(sf, pid) == 0


def test_a_keyless_user_creates_by_hand_and_can_edit_at_once(
    pg_session_factory, client_for, backfills
):
    """Contract test 10."""
    sf = pg_session_factory
    uid = _user(sf, "nokey@umu.se")
    with sf() as s:
        assert s.scalar(select(UserApiKey.id).where(UserApiKey.user_id == uid)) is None
    client = client_for(uid)

    r = client.post(
        "/api/profiles",
        json={"name": "Hand", "fill": "by_hand", "mission_text": "We study imaging."},
    )
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert _jobs(sf, pid) == 0

    detail = client.get(f"/api/profiles/{pid}").json()
    assert (detail["bootstrap_status"], detail["can_edit"], detail["description"]) == (
        None,
        True,
        "We study imaging.",
    )
    edit = client.put(
        f"/api/profiles/{pid}", json={"description": "Edited at once.", "level": "group"}
    )
    assert edit.status_code == 200, edit.text


def test_by_hand_refuses_publication_fields(pg_session_factory, client_for, backfills):
    """They are only used by drafting; dropping them silently would lose them."""
    sf = pg_session_factory
    uid = _user(sf, "pubs@umu.se")
    r = client_for(uid).post(
        "/api/profiles",
        json={"name": "Hand", "fill": "by_hand", "pasted_grants": "Grant A"},
    )
    assert r.status_code == 400, r.text
    assert r.json()["error"]["message"] == (
        "publications and past grants are only used when drafting"
    )
    with sf() as s:
        assert s.scalar(select(func.count()).select_from(Profile)) == 0


def test_drafting_is_still_the_default(pg_session_factory, client_for, backfills):
    sf = pg_session_factory
    uid = _user(sf, "draft@umu.se")
    r = client_for(uid).post("/api/profiles", json={"name": "Drafted", "mission_text": "X"})
    assert r.status_code == 200, r.text
    assert _jobs(sf, r.json()["id"]) == 1
    assert backfills == []


def test_by_hand_queues_matching_only_when_there_is_a_description(
    pg_session_factory, client_for, backfills
):
    """A by-hand profile with a description starts matching at once. One
    without starts on its first save in the edit form (update_profile
    schedules on a changed rank fingerprint)."""
    sf = pg_session_factory
    uid = _user(sf, "match@umu.se")
    client = client_for(uid)

    empty = client.post("/api/profiles", json={"name": "Empty", "fill": "by_hand"})
    assert empty.status_code == 200, empty.text
    assert backfills == []

    full = client.post(
        "/api/profiles",
        json={"name": "Full", "fill": "by_hand", "mission_text": "We study imaging."},
    )
    assert full.status_code == 200, full.text
    assert [(c["profile_id"], c["refresh_embedding"]) for c in backfills] == [
        (full.json()["id"], True)
    ]


# Create trims the name the same way rename (PUT /api/profiles/{id}) does, so
# "Lab " and "Lab" cannot both exist and a blank name cannot be stored. The
# Edit page always sends the name; untrimmed stored names made an ordinary save
# rename or clash (final review of slice 3, ESCALATE E1).


@pytest.mark.parametrize("fill", ["by_hand", "draft"])
def test_create_trims_the_name(pg_session_factory, client_for, backfills, fill):
    sf = pg_session_factory
    uid = _user(sf, f"trim-{fill}@umu.se")
    r = client_for(uid).post("/api/profiles", json={"name": "  Lab  ", "fill": fill})
    assert r.status_code == 200, r.text
    with sf() as s:
        assert s.get(Profile, r.json()["id"]).name == "Lab"


@pytest.mark.parametrize("name", ["", "   ", "x" * 201])
def test_create_refuses_a_blank_or_too_long_name(pg_session_factory, client_for, backfills, name):
    sf = pg_session_factory
    uid = _user(sf, "blank@umu.se")
    r = client_for(uid).post("/api/profiles", json={"name": name, "fill": "by_hand"})
    assert r.status_code == 400, r.text
    assert r.json()["error"]["message"] == "name must be 1 to 200 characters"
    with sf() as s:
        assert s.scalar(select(func.count()).select_from(Profile)) == 0


def test_a_name_with_edge_spaces_clashes_with_its_trimmed_twin(
    pg_session_factory, client_for, backfills
):
    sf = pg_session_factory
    client = client_for(_user(sf, "twin@umu.se"))
    assert client.post("/api/profiles", json={"name": "Lab", "fill": "by_hand"}).status_code == 200
    r = client.post("/api/profiles", json={"name": " Lab ", "fill": "by_hand"})
    assert r.status_code == 409, r.text
    assert r.json()["error"]["message"] == "profile name already exists"
