"""GET /api/profiles/{id}/funders and PUT /api/profiles/{id}/funders/{slug}:
owner-only, one funder per request, refuses unknown slugs."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from grant_lab.auth.session_cookie import SessionSigner
from grant_lab.db.models import (
    Profile,
    ProfileExcludedSource,
    ProfileKind,
    ProfileViewer,
    RankingJob,
    User,
)
from tests.freshness_helpers import enqueue_job, make_call

LIST = "/api/profiles/{}/funders"
ONE = "/api/profiles/{}/funders/{}"


def _app(monkeypatch, pg_url, make_app):
    monkeypatch.setenv("DATABASE_URL", pg_url)
    monkeypatch.setenv("SESSION_SECRET", "test-secret-at-least-16-chars")
    monkeypatch.setenv("ALLOWED_EMAIL_DOMAINS", "umu.se")
    monkeypatch.setenv("APP_BASE_URL", "http://testserver")
    return make_app()


def _user(sf, email: str, *, admin: bool = False) -> int:
    with sf() as s:
        u = User(status="active", email=email, session_epoch=0, is_admin=admin)
        s.add(u)
        s.commit()
        return u.id


def _client(app, test_client_factory, uid: int):
    client = test_client_factory(app)
    signer: SessionSigner = app.state.session_signer
    client.cookies.set("session", signer.make(user_id=uid, session_epoch=0))
    return client


@pytest.fixture()
def world(pg_session_factory):
    """A private profile owned by `owner`, shared with `viewer`."""
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    viewer = _user(sf, "viewer@umu.se")
    stranger = _user(sf, "stranger@umu.se")
    admin = _user(sf, "admin@umu.se", admin=True)
    with sf() as s:
        p = Profile(
            name="P",
            kind=ProfileKind.ORGANIZATIONAL_UNIT,
            description="",
            structured={},
            created_by=owner,
            visibility="private",
        )
        s.add(p)
        s.flush()
        s.add(ProfileViewer(profile_id=p.id, user_id=viewer))
        s.commit()
        pid = p.id
    return {"owner": owner, "viewer": viewer, "stranger": stranger, "admin": admin, "pid": pid}


def test_the_owner_lists_funders_all_on(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory, world
):
    app = _app(monkeypatch, pg_url, make_app)
    r = _client(app, test_client_factory, world["owner"]).get(LIST.format(world["pid"]))
    assert r.status_code == 200, r.text
    assert [(f["slug"], f["included"]) for f in r.json()["funders"]] == [
        ("eu_portal", True),
        ("vinnova", True),
    ]


def test_the_owner_switches_one_off_and_its_queued_job_goes(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory, world
):
    with pg_session_factory() as s:
        v = make_call(s, source_slug="vinnova")
        job_id = enqueue_job(s, call_id=v.id, profile_id=world["pid"])
        s.commit()
    app = _app(monkeypatch, pg_url, make_app)
    client = _client(app, test_client_factory, world["owner"])

    r = client.put(ONE.format(world["pid"], "vinnova"), json={"included": False})

    assert r.status_code == 200, r.text
    assert {f["slug"]: f["included"] for f in r.json()["funders"]} == {
        "eu_portal": True,
        "vinnova": False,
    }
    assert client.get(LIST.format(world["pid"])).json() == r.json()
    with pg_session_factory() as s:
        assert s.get(RankingJob, job_id) is None


def test_two_tabs_that_each_switch_a_different_funder_both_stick(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory, world
):
    """Plan review 2026-12-04, P2: with a whole-list body, the second tab (which
    still saw Vinnova on) switched Vinnova back on. One funder per request
    cannot do that."""
    app = _app(monkeypatch, pg_url, make_app)
    tab_1 = _client(app, test_client_factory, world["owner"])
    tab_2 = _client(app, test_client_factory, world["owner"])

    assert tab_1.put(ONE.format(world["pid"], "vinnova"), json={"included": False}).is_success
    assert tab_2.put(ONE.format(world["pid"], "eu_portal"), json={"included": False}).is_success

    funders = tab_1.get(LIST.format(world["pid"])).json()["funders"]
    assert {f["slug"]: f["included"] for f in funders} == {"eu_portal": False, "vinnova": False}


def test_an_unknown_funder_is_refused_and_nothing_is_written(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory, world
):
    app = _app(monkeypatch, pg_url, make_app)
    r = _client(app, test_client_factory, world["owner"]).put(
        ONE.format(world["pid"], "nope"), json={"included": False}
    )
    assert r.status_code == 404
    assert "unknown funder" in r.text
    with pg_session_factory() as s:
        assert s.scalars(select(ProfileExcludedSource)).all() == []


@pytest.mark.parametrize(("who", "status"), [("viewer", 403), ("stranger", 404), ("admin", 200)])
def test_only_the_owner_or_an_admin_may_read_or_set_funders(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory, world, who, status
):
    app = _app(monkeypatch, pg_url, make_app)
    client = _client(app, test_client_factory, world[who])
    assert client.get(LIST.format(world["pid"])).status_code == status
    put = client.put(ONE.format(world["pid"], "vinnova"), json={"included": False})
    assert put.status_code == status
