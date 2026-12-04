import base64
import os

from sqlalchemy import select

from grant_lab.auth.session_cookie import SessionSigner
from grant_lab.db.models import User, UserApiKey

KEY = "sk-ant-api03-" + "E" * 40 + "api1"
KEY2 = "sk-ant-api03-" + "F" * 40 + "api2"


def _app(monkeypatch, pg_url, make_app, *, storage=True):
    monkeypatch.setenv("DATABASE_URL", pg_url)
    monkeypatch.setenv("SESSION_SECRET", "test-secret-at-least-16-chars")
    monkeypatch.setenv("ALLOWED_EMAIL_DOMAINS", "umu.se")
    monkeypatch.setenv("APP_BASE_URL", "http://testserver")
    if storage:
        monkeypatch.setenv("API_KEY_KEK", base64.urlsafe_b64encode(os.urandom(32)).decode())
    else:
        monkeypatch.delenv("API_KEY_KEK", raising=False)
    return make_app()


def _client(app, sf, test_client_factory, email="u@umu.se"):
    with sf() as s:
        u = User(status="active", email=email, session_epoch=0)
        s.add(u)
        s.commit()
        uid = u.id
    client = test_client_factory(app)
    signer: SessionSigner = app.state.session_signer
    client.cookies.set("session", signer.make(user_id=uid, session_epoch=0))
    return client, uid


class FakeChecker:
    def __init__(self, outcome="working"):
        self.outcome = outcome
        self.calls: list[str] = []

    def __call__(self, key: str):
        self.calls.append(key)
        return self.outcome


def test_save_shows_last4_only_and_settings_reports_it(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory
):
    app = _app(monkeypatch, pg_url, make_app)
    app.state.key_checker = checker = FakeChecker()
    client, uid = _client(app, pg_session_factory, test_client_factory)
    r = client.put("/api/me/api-key", json={"api_key": f"  {KEY}\n"})
    assert r.status_code == 200, r.text
    assert r.json()["last4"] == "api1" and r.json()["status"] == "working"
    assert checker.calls == [KEY]  # stripped before checking
    assert KEY not in r.text
    s = client.get("/api/me/settings").json()
    assert s["api_key_storage_enabled"] is True
    assert s["api_key"]["last4"] == "api1"
    with pg_session_factory() as db:
        assert db.scalar(select(UserApiKey.version).where(UserApiKey.user_id == uid)) is not None


def _version(sf, uid):
    with sf() as db:
        return db.scalar(select(UserApiKey.version).where(UserApiKey.user_id == uid))


def test_replace_and_readd_always_raise_the_version(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory
):
    app = _app(monkeypatch, pg_url, make_app)
    app.state.key_checker = FakeChecker()
    client, uid = _client(app, pg_session_factory, test_client_factory)
    assert client.put("/api/me/api-key", json={"api_key": KEY}).status_code == 200
    v1 = _version(pg_session_factory, uid)
    r = client.put("/api/me/api-key", json={"api_key": KEY2})
    assert r.status_code == 200 and r.json()["last4"] == "api2"
    v2 = _version(pg_session_factory, uid)
    assert client.delete("/api/me/api-key").json() == {"deleted": True}
    assert client.put("/api/me/api-key", json={"api_key": KEY}).status_code == 200
    v3 = _version(pg_session_factory, uid)
    assert v1 < v2 < v3


def test_rejected_and_unavailable_save_nothing(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory
):
    app = _app(monkeypatch, pg_url, make_app)
    client, uid = _client(app, pg_session_factory, test_client_factory)
    for outcome, words in (("rejected", "did not accept"), ("unavailable", "couldn't reach")):
        app.state.key_checker = FakeChecker(outcome)
        r = client.put("/api/me/api-key", json={"api_key": KEY})
        assert r.status_code == 400
        assert words in r.json()["error"]["message"].lower()
        assert KEY not in r.text
    with pg_session_factory() as db:
        assert db.scalar(select(UserApiKey).where(UserApiKey.user_id == uid)) is None


def test_out_of_credit_is_saved_with_that_status(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory
):
    app = _app(monkeypatch, pg_url, make_app)
    app.state.key_checker = FakeChecker("out_of_credit")
    client, _ = _client(app, pg_session_factory, test_client_factory)
    r = client.put("/api/me/api-key", json={"api_key": KEY})
    assert r.status_code == 200 and r.json()["status"] == "out_of_credit"


def test_bad_shape_is_refused_without_calling_anthropic_or_echoing(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory
):
    app = _app(monkeypatch, pg_url, make_app)
    app.state.key_checker = checker = FakeChecker()
    client, _ = _client(app, pg_session_factory, test_client_factory)
    for bad in (
        "hello",
        "sk-ant-short",
        "sk-ant-" + "x" * 1000,
        "sk-ant-api03-" + "G" * 30 + " space",
    ):
        r = client.put("/api/me/api-key", json={"api_key": bad})
        assert r.status_code == 400, bad
        assert bad not in r.text and bad[:20] not in r.text
    assert checker.calls == []


def test_malformed_bodies_never_echo_the_key(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory
):
    # Pydantic puts the rejected input into each 422 error. These three bodies
    # fail validation BEFORE the handler runs, so only the shared 422 handler
    # can keep the key out of the reply.
    app = _app(monkeypatch, pg_url, make_app)
    app.state.key_checker = checker = FakeChecker()
    client, _ = _client(app, pg_session_factory, test_client_factory)
    for body in ({"api_key": [KEY]}, {"apikey": KEY}, KEY):
        r = client.put("/api/me/api-key", json=body)
        assert r.status_code == 422, body
        assert KEY not in r.text and KEY[13:-4] not in r.text, body
    assert checker.calls == []


def test_a_session_revoked_during_the_check_saves_nothing(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory
):
    # The check is a slow network call. A logout or an admin reset can land
    # while it runs; the save must notice under the user lock.
    app = _app(monkeypatch, pg_url, make_app)
    client, uid = _client(app, pg_session_factory, test_client_factory)

    def revoke_then_work(key: str) -> str:
        with pg_session_factory() as db:
            db.get(User, uid).session_epoch = 1
            db.commit()
        return "working"

    app.state.key_checker = revoke_then_work
    r = client.put("/api/me/api-key", json={"api_key": KEY})
    assert r.status_code == 401
    with pg_session_factory() as db:
        assert db.scalar(select(UserApiKey).where(UserApiKey.user_id == uid)) is None


def test_delete(monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory):
    app = _app(monkeypatch, pg_url, make_app)
    app.state.key_checker = FakeChecker()
    client, _ = _client(app, pg_session_factory, test_client_factory)
    client.put("/api/me/api-key", json={"api_key": KEY})
    assert client.delete("/api/me/api-key").json() == {"deleted": True}
    assert client.delete("/api/me/api-key").json() == {"deleted": False}
    assert client.get("/api/me/settings").json()["api_key"] is None


def test_storage_off(monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory):
    app = _app(monkeypatch, pg_url, make_app, storage=False)
    app.state.key_checker = checker = FakeChecker()
    client, _ = _client(app, pg_session_factory, test_client_factory)
    assert client.get("/api/me/settings").json()["api_key_storage_enabled"] is False
    r = client.put("/api/me/api-key", json={"api_key": KEY})
    assert r.status_code == 400 and "not set up" in r.json()["error"]["message"]
    assert checker.calls == []


def test_signed_out_is_401(monkeypatch, pg_url, make_app, test_client_factory):
    app = _app(monkeypatch, pg_url, make_app)
    client = test_client_factory(app)
    assert client.put("/api/me/api-key", json={"api_key": KEY}).status_code == 401
    assert client.delete("/api/me/api-key").status_code == 401


def test_checks_are_rate_limited_per_user(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory
):
    app = _app(monkeypatch, pg_url, make_app)
    app.state.key_checker = checker = FakeChecker("rejected")
    client, _ = _client(app, pg_session_factory, test_client_factory)
    codes = [client.put("/api/me/api-key", json={"api_key": KEY}).status_code for _ in range(6)]
    assert codes == [400] * 5 + [429]
    assert len(checker.calls) == 5


def test_the_key_check_rate_limit_is_per_user_not_shared(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory
):
    app = _app(monkeypatch, pg_url, make_app)
    app.state.key_checker = checker = FakeChecker("rejected")
    a, _ = _client(app, pg_session_factory, test_client_factory, email="a@umu.se")
    b, _ = _client(app, pg_session_factory, test_client_factory, email="b@umu.se")
    codes = [a.put("/api/me/api-key", json={"api_key": KEY}).status_code for _ in range(6)]
    assert codes == [400] * 5 + [429]
    assert len(checker.calls) == 5
    # A is locked out; B has used none of their own budget.
    assert b.put("/api/me/api-key", json={"api_key": KEY2}).status_code == 400
    assert checker.calls[-1] == KEY2 and len(checker.calls) == 6
