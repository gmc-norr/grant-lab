"""Two concurrent mutations on one profile row, now that a
handover is an offer the recipient accepts.

FIXTURES: this repo has no `client`, `session_factory`, `owner_profile`,
`auth_headers` or `make_user`. Auth is a signed session COOKIE, not a header.
Module-local helpers, in the idiom of tests/test_api_profile_handover.py.
"""

import threading

from fastapi.testclient import TestClient

from grant_lab.auth.session_cookie import SessionSigner
from grant_lab.db.models import Profile, ProfileHandoverOffer, ProfileKind, User

# Hard bound on every join AND on the barrier. pyproject.toml's 120s
# pytest-timeout uses method=signal, which interrupts only the MAIN thread --
# a worker wedged inside a blocked `SELECT ... FOR UPDATE` is not interrupted
# by it and can hold an xdist worker's Postgres connection open. A bounded
# join turns a future regression into a legible failure instead of a stall.
JOIN_TIMEOUT = 30


def _setup(make_app, monkeypatch, pg_url):
    monkeypatch.setenv("DATABASE_URL", pg_url)
    monkeypatch.setenv("SESSION_SECRET", "test-secret-at-least-16-chars")
    monkeypatch.setenv("ALLOWED_EMAIL_DOMAINS", "umu.se")
    monkeypatch.setenv("APP_BASE_URL", "http://testserver")
    return make_app()


def _client_for(app, uid):
    signer: SessionSigner = app.state.session_signer
    c = TestClient(app)
    c.cookies.set("session", signer.make(user_id=uid))
    return c


def _user(session, email):
    u = User(email=email, name=email, status="active")
    session.add(u)
    session.flush()
    return u


def _profile(session, owner):
    p = Profile(
        name="P",
        kind=ProfileKind.ORGANIZATIONAL_UNIT,
        level="group",
        description="",
        structured={},
        created_by=owner.id,
        visibility="private",
    )
    session.add(p)
    session.flush()
    return p


def _open_offer(session, profile, sender, recipient) -> ProfileHandoverOffer:
    o = ProfileHandoverOffer(
        profile_id=profile.id,
        from_user_id=sender.id,
        to_user_id=recipient.id,
        offered_by_user_id=sender.id,
    )
    session.add(o)
    session.flush()
    return o


def _run_two(fns):
    """Fire both under a barrier, joining with a HARD TIMEOUT.

    The barrier needs its own timeout as well as the joins: a bare
    threading.Barrier(2) blocks FOREVER if one thread dies before reaching it,
    which is the realistic way this harness hangs -- an exception in setup, not
    in the lock. (The row lock itself is not a deadlock hazard here: the
    barrier sits BEFORE the request, so no thread ever waits on it while
    holding or requesting the lock. Measured across 12 runs, longest 7.0s.)
    """
    barrier = threading.Barrier(2, timeout=JOIN_TIMEOUT)
    errors = []

    def wrap(fn):
        def go():
            try:
                barrier.wait()
                fn()
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))

        return go

    # daemon=True is load-bearing, not hygiene. The joins below are bounded and
    # the callers assert `not is_alive()`, so a wedged worker becomes a legible
    # FAILED -- but a non-daemon thread is then joined with NO timeout by
    # CPython's threading._shutdown() at interpreter exit, so the very
    # regression this file exists to catch would stall the xdist worker forever
    # after reporting its red. Daemon threads are abandoned at exit instead.
    ts = [threading.Thread(target=wrap(f), daemon=True) for f in fns]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=JOIN_TIMEOUT)
    return [t.is_alive() for t in ts], errors


def test_an_accept_and_a_withdraw_do_not_both_succeed(
    make_app, monkeypatch, pg_url, pg_session_factory
):
    """Exactly ONE wins, and the offer row agrees with the owner column.

    Both routes take the PROFILE row lock first (_profile_for_edit for the
    withdraw, _open_offer_for_recipient for the accept) and read the offer's
    status only after it. Without that, both read 'open', both commit, and the
    profile moves to the recipient while its offer says 'withdrawn'.

    The loser's status depends on who won: an accept after a withdraw gets 409
    ("no longer open"); a withdraw after an accept gets 404, because the old
    owner of a private profile can no longer read it. Count the 200s only.
    """
    app = _setup(make_app, monkeypatch, pg_url)
    with pg_session_factory() as s:
        owner = _user(s, "owner@umu.se")
        b = _user(s, "b@umu.se")
        p = _profile(s, owner)
        o = _open_offer(s, p, owner, b)
        s.commit()
        pid, oid, bid, offer_id = p.id, owner.id, b.id, o.id

    codes: dict[str, int] = {}
    owner_client, b_client = _client_for(app, oid), _client_for(app, bid)
    alive, errors = _run_two(
        [
            lambda: codes.__setitem__(
                "withdraw",
                owner_client.delete(
                    f"/api/profiles/{pid}/offer", params={"offer_id": offer_id}
                ).status_code,
            ),
            lambda: codes.__setitem__(
                "accept", b_client.post(f"/api/profile-offers/{offer_id}/accept").status_code
            ),
        ]
    )
    assert not any(alive), f"HUNG: threads still alive after {JOIN_TIMEOUT}s"
    assert not errors, errors

    with pg_session_factory() as s:
        status = s.get(ProfileHandoverOffer, offer_id).status
        owner_now = s.get(Profile, pid).created_by
    assert list(codes.values()).count(200) == 1, codes
    if codes["accept"] == 200:
        assert (status, owner_now) == ("accepted", bid)
    else:
        assert (status, owner_now) == ("withdrawn", oid)


def test_an_accept_and_a_viewer_add_do_not_error(make_app, monkeypatch, pg_url, pg_session_factory):
    """A no-500, no-hang smoke check across two DIFFERENT endpoints that lock
    the same profile row: the owner adds a viewer while the recipient accepts.

    It is NOT the control proving the lock: its only observable is a raised
    exception, and a 403 or 404 is a response, not an exception. The control is
    test_an_edit_in_flight_holds_the_row_so_an_accept_waits_for_it. Do NOT
    "strengthen" this to a fixed winner: the order is nondeterministic.
    """
    app = _setup(make_app, monkeypatch, pg_url)
    with pg_session_factory() as s:
        owner = _user(s, "owner2@umu.se")
        b = _user(s, "b2@umu.se")
        v = _user(s, "v2@umu.se")
        p = _profile(s, owner)
        o = _open_offer(s, p, owner, b)
        s.commit()
        pid, oid, bid, v_email, offer_id = p.id, owner.id, b.id, v.email, o.id

    owner_client, b_client = _client_for(app, oid), _client_for(app, bid)
    codes = []
    alive, errors = _run_two(
        [
            lambda: codes.append(
                ("accept", b_client.post(f"/api/profile-offers/{offer_id}/accept").status_code)
            ),
            lambda: codes.append(
                (
                    "viewer",
                    owner_client.post(
                        f"/api/profiles/{pid}/viewers", json={"email": v_email}
                    ).status_code,
                )
            ),
        ]
    )
    assert not any(alive), f"HUNG: threads still alive after {JOIN_TIMEOUT}s"
    assert not errors, f"a concurrent mutation raised: {errors}"
    assert all(code < 500 for _, code in codes), codes


def test_an_edit_in_flight_holds_the_row_so_an_accept_waits_for_it(
    make_app, monkeypatch, pg_url, pg_session_factory
):
    """An ordinary edit and an accept must commit in ONE order.

    update_profile used to authorize against an unlocked `session.get`. The
    beta review (2026-10-31, F6) paused an edit just after that check,
    transferred the private profile away (no read kept), then resumed: both
    returned 200, and the NEW owner's profile carried the OLD owner's write,
    made after they had lost access.

    Pause the edit after authorization (its first build_profile_text call),
    then start the accept. With the row lock the accept must WAIT -- seen
    as a backend waiting on a Lock in pg_stat_activity. Without it the
    accept simply finishes while the edit is still paused. Both outcomes are
    observed, not timed: the loop ends on whichever happens first.
    """
    import time

    from sqlalchemy import text

    from grant_lab.profiles import post_edit
    from grant_lab.web.api import profiles as profiles_api

    monkeypatch.setattr(post_edit, "refresh_and_backfill_in_background", lambda **kw: None)
    app = _setup(make_app, monkeypatch, pg_url)
    with pg_session_factory() as s:
        owner = _user(s, "owner3@umu.se")
        b = _user(s, "b3@umu.se")
        p = _profile(s, owner)
        o = _open_offer(s, p, owner, b)
        s.commit()
        pid, oid, bid, offer_id = p.id, owner.id, b.id, o.id

    paused, release = threading.Event(), threading.Event()
    real_build = profiles_api.build_profile_text
    first = [True]

    def pausing_build(profile):
        if first[0]:
            first[0] = False
            paused.set()
            release.wait(timeout=JOIN_TIMEOUT)
        return real_build(profile)

    monkeypatch.setattr(profiles_api, "build_profile_text", pausing_build)

    results = {}
    accept_done = threading.Event()

    def edit():
        c = _client_for(app, oid)
        results["edit"] = c.put(
            f"/api/profiles/{pid}", json={"description": "written while owner", "level": "group"}
        ).status_code

    def accept():
        c = _client_for(app, bid)
        results["accept"] = c.post(f"/api/profile-offers/{offer_id}/accept").status_code
        accept_done.set()

    te = threading.Thread(target=edit, daemon=True)
    te.start()
    assert paused.wait(timeout=JOIN_TIMEOUT), "the edit never reached its authorization pause"
    tt = threading.Thread(target=accept, daemon=True)
    tt.start()

    waiting_query = None
    deadline = time.monotonic() + JOIN_TIMEOUT
    try:
        while time.monotonic() < deadline and not accept_done.is_set():
            with pg_session_factory() as s:
                waiting_query = s.execute(
                    text(
                        "SELECT query FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock' "
                        "LIMIT 1"
                    )
                ).scalar_one_or_none()
            if waiting_query is not None:
                break
            time.sleep(0.05)
        finished_while_edit_paused = accept_done.is_set()
    finally:
        release.set()
        te.join(timeout=JOIN_TIMEOUT)
        tt.join(timeout=JOIN_TIMEOUT)

    assert not te.is_alive() and not tt.is_alive(), f"HUNG after {JOIN_TIMEOUT}s"
    assert not finished_while_edit_paused, (
        "the accept committed while an authorized edit was still in flight; "
        f"the edit then wrote after its author lost access: {results}"
    )
    assert waiting_query is not None, "the accept never waited on a lock"
    # The wait must be on the accept's locking READ of the profile row.
    # Without FOR UPDATE the accept still waits, but on its UPDATE of
    # created_by, after it has already authorized against an unlocked read.
    q = " ".join(waiting_query.split()).upper()
    assert q.startswith("SELECT") and "FOR UPDATE" in q, (
        f"the accept waited on its write, not on the locking read: {waiting_query!r}"
    )
    # The edit ran as owner and committed first; then the accept went through.
    assert results == {"edit": 200, "accept": 200}
    with pg_session_factory() as s:
        row = s.get(Profile, pid)
        assert (row.created_by, row.description) == (bid, "written while owner")


def test_an_accept_that_waited_on_the_profile_lock_sees_the_offer_withdrawn_meanwhile(
    make_app, monkeypatch, pg_url, pg_session_factory
):
    """The accept's status check must read the offer AFTER the profile lock.

    _open_offer_for_recipient reads the offer once to find its profile, locks
    the profile row, then reads the offer again for its status. That first
    read puts the row in the session's identity map, so the second read needs
    populate_existing: without it SQLAlchemy hands back the object it already
    holds, still 'open', and an accept that waited out a withdraw moves the
    profile while the owner was told "withdrawn".

    test_an_accept_and_a_withdraw_do_not_both_succeed catches that only when
    the thread timing happens to put the accept's first read before the
    withdraw (the review measured red in 7 of 10 runs). This test fixes the
    order instead: it holds the profile row lock itself, waits until the
    accept is SEEN blocked on that lock in pg_stat_activity (so its first read
    is done and saw 'open'), withdraws the offer in the same transaction, and
    commits to let the accept through.
    """
    import time
    from datetime import UTC, datetime

    from sqlalchemy import select, text

    app = _setup(make_app, monkeypatch, pg_url)
    with pg_session_factory() as s:
        owner = _user(s, "owner4@umu.se")
        b = _user(s, "b4@umu.se")
        p = _profile(s, owner)
        o = _open_offer(s, p, owner, b)
        s.commit()
        pid, oid, bid, offer_id = p.id, owner.id, b.id, o.id

    result: dict[str, object] = {}
    accept_done = threading.Event()

    def accept():
        try:
            r = _client_for(app, bid).post(f"/api/profile-offers/{offer_id}/accept")
            result["status"], result["body"] = r.status_code, r.json()
        except Exception as e:  # noqa: BLE001
            result["error"] = repr(e)
        finally:
            accept_done.set()

    holder = pg_session_factory()
    t = None
    waiting_query = None
    try:
        holder.execute(select(Profile).where(Profile.id == pid).with_for_update()).scalar_one()
        holder_pid = holder.execute(text("SELECT pg_backend_pid()")).scalar_one()

        t = threading.Thread(target=accept, daemon=True)
        t.start()

        # Wait for a backend blocked BY THE HOLDER, not just any Lock wait.
        deadline = time.monotonic() + JOIN_TIMEOUT
        while time.monotonic() < deadline and not accept_done.is_set():
            with pg_session_factory() as probe:
                waiting_query = probe.execute(
                    text(
                        "SELECT query FROM pg_stat_activity "
                        "WHERE wait_event_type = 'Lock' "
                        "AND :holder = ANY(pg_blocking_pids(pid)) "
                        "LIMIT 1"
                    ),
                    {"holder": holder_pid},
                ).scalar_one_or_none()
            if waiting_query is not None:
                break
            time.sleep(0.05)
        finished_before_withdraw = accept_done.is_set()

        # Withdraw while the accept waits, then commit: that releases the lock.
        offer = holder.get(ProfileHandoverOffer, offer_id)
        offer.status, offer.resolved_at = "withdrawn", datetime.now(UTC)
        holder.commit()
    finally:
        holder.close()
        if t is not None:
            t.join(timeout=JOIN_TIMEOUT)

    assert t is not None and not t.is_alive(), f"HUNG after {JOIN_TIMEOUT}s"
    assert not finished_before_withdraw, (
        f"the accept finished while the profile row was locked: {result}"
    )
    assert waiting_query is not None, "the accept never waited on the profile lock"
    # The wait must be on the accept's locking READ of the profile row, not on
    # a later write (which is where it waits if the FOR UPDATE is dropped).
    q = " ".join(waiting_query.split()).upper()
    assert q.startswith("SELECT") and "FOR UPDATE" in q, (
        f"the accept waited on a write, not on the locking read: {waiting_query!r}"
    )
    assert "error" not in result, result["error"]
    assert (result["status"], result["body"]) == (
        409,
        {"error": {"code": "conflict", "message": "this offer is no longer open"}},
    ), result
    with pg_session_factory() as s:
        assert s.get(Profile, pid).created_by == oid
        assert s.get(ProfileHandoverOffer, offer_id).status == "withdrawn"
