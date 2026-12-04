"""Contract (spec 2026-12-03, tests 1 and 6): a saved key is write-only.

No GET route returns it, no log line carries it, and no DB column holds it.
Walks every GET route the app registers, so a new route is covered without
anyone remembering to add it here.
"""

import base64
import logging
import os
import re

from sqlalchemy import text

from grant_lab.db.models import User

KEY = "sk-ant-api03-" + "Hq7" * 15 + "lk42"
NEEDLES = (KEY, KEY[13:-4], KEY[20:40])


def _found(blob: str) -> list[str]:
    return [n for n in NEEDLES if n in blob]


def test_a_saved_key_never_comes_back(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory, caplog
):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("DATABASE_URL", pg_url)
    monkeypatch.setenv("SESSION_SECRET", "test-secret-at-least-16-chars")
    monkeypatch.setenv("ALLOWED_EMAIL_DOMAINS", "umu.se")
    monkeypatch.setenv("APP_BASE_URL", "http://testserver")
    monkeypatch.setenv("SPA_MODE", "disabled")  # no proxying to a Vite dev server
    monkeypatch.setenv("API_KEY_KEK", base64.urlsafe_b64encode(os.urandom(32)).decode())
    app = make_app()
    app.state.key_checker = lambda key: "working"
    with pg_session_factory() as s:
        u = User(status="active", email="leak@umu.se", session_epoch=0, is_admin=True)
        s.add(u)
        s.commit()
        uid = u.id
    client = test_client_factory(app)
    client.cookies.set("session", app.state.session_signer.make(user_id=uid, session_epoch=0))

    r = client.put("/api/me/api-key", json={"api_key": KEY})
    assert r.status_code == 200
    assert _found(r.text) == []

    # Every GET route. Path parameters get "1" (most ids here are 1 or absent;
    # a 404 body must not carry the key either). Admin, so admin routes answer.
    paths = sorted(
        {
            re.sub(r"\{[^}]+\}", "1", route.path)
            for route in app.routes
            if "GET" in getattr(route, "methods", set())
        }
    )
    # The walk must cover the real surface, not an empty list: 23 GET paths
    # measured at the plan's base (2026-12-04, SPA_MODE=disabled).
    assert len(paths) >= 20
    for path in paths:
        resp = client.get(path, follow_redirects=False)
        assert _found(resp.text) == [], path

    # The DB: every column of every table that could hold it, as Postgres stores it.
    with pg_session_factory() as s:
        row = (
            s.execute(text("SELECT * FROM user_api_keys WHERE user_id = :u"), {"u": uid})
            .mappings()
            .one()
        )
    for name, value in row.items():
        blob = bytes(value) if isinstance(value, bytes | memoryview) else str(value).encode()
        assert not any(n.encode() in blob for n in NEEDLES), name

    # The logs, including every record's extra fields.
    assert caplog.records
    logged = "\n".join(rec.getMessage() + repr(rec.__dict__) for rec in caplog.records)
    assert _found(logged) == []
