import os
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from grant_lab.db.models import User, UserApiKey
from grant_lab.keys.envelope import LocalMasterKey
from grant_lab.keys.store import delete_key, key_summary, reveal_key, save_key

KEY1 = "sk-ant-api03-" + "B" * 40 + "k1k1"
KEY2 = "sk-ant-api03-" + "C" * 40 + "k2k2"
T0 = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)


def _user(sf, email="k@umu.se") -> int:
    with sf() as s:
        u = User(status="active", email=email, session_epoch=0)
        s.add(u)
        s.commit()
        return u.id


def test_save_then_reveal_and_summary(pg_session_factory):
    m = LocalMasterKey(os.urandom(32))
    uid = _user(pg_session_factory)
    with pg_session_factory() as s:
        assert save_key(s, user_id=uid, plaintext=KEY1, status="working", master=m, now=T0) >= 1
        s.commit()
    with pg_session_factory() as s:
        assert reveal_key(s, user_id=uid, master=m) == KEY1
        summary = key_summary(s, user_id=uid)
    assert summary is not None
    assert (summary.last4, summary.status, summary.checked_at) == ("k1k1", "working", T0)


def test_replace_raises_version_and_keeps_created_at(pg_session_factory):
    m = LocalMasterKey(os.urandom(32))
    uid = _user(pg_session_factory)
    with pg_session_factory() as s:
        v1 = save_key(s, user_id=uid, plaintext=KEY1, status="working", master=m, now=T0)
        s.commit()
    with pg_session_factory() as s:
        created = s.scalar(select(UserApiKey.created_at).where(UserApiKey.user_id == uid))
        later = T0 + timedelta(hours=1)
        v2 = save_key(s, user_id=uid, plaintext=KEY2, status="out_of_credit", master=m, now=later)
        s.commit()
    assert v2 > v1
    with pg_session_factory() as s:
        row = s.scalar(select(UserApiKey).where(UserApiKey.user_id == uid))
        assert row is not None
        assert (row.version, row.status, row.last4, row.created_at) == (
            v2,
            "out_of_credit",
            "k2k2",
            created,
        )
        assert reveal_key(s, user_id=uid, master=m) == KEY2


def test_delete_then_save_again_never_reuses_a_version(pg_session_factory):
    m = LocalMasterKey(os.urandom(32))
    uid = _user(pg_session_factory)
    with pg_session_factory() as s:
        v1 = save_key(s, user_id=uid, plaintext=KEY1, status="working", master=m, now=T0)
        s.commit()
        assert delete_key(s, user_id=uid) is True
        s.commit()
        v2 = save_key(s, user_id=uid, plaintext=KEY2, status="working", master=m, now=T0)
        s.commit()
    assert v2 > v1


def test_no_column_holds_the_plaintext(pg_session_factory):
    m = LocalMasterKey(os.urandom(32))
    uid = _user(pg_session_factory)
    with pg_session_factory() as s:
        save_key(s, user_id=uid, plaintext=KEY1, status="working", master=m, now=T0)
        s.commit()
    with pg_session_factory() as s:
        # Every column, cast to text, straight from Postgres: not the ORM's view.
        row = (
            s.execute(text("SELECT * FROM user_api_keys WHERE user_id = :u"), {"u": uid})
            .mappings()
            .one()
        )
    assert row  # the gate below must see a real row, not an empty result
    body = KEY1[len("sk-ant-api03-") : -4]
    for name, value in row.items():
        blob = value if isinstance(value, bytes | memoryview) else str(value).encode()
        assert KEY1.encode() not in bytes(blob), name
        assert body.encode() not in bytes(blob), name


def test_delete(pg_session_factory):
    m = LocalMasterKey(os.urandom(32))
    uid = _user(pg_session_factory)
    with pg_session_factory() as s:
        save_key(s, user_id=uid, plaintext=KEY1, status="working", master=m, now=T0)
        s.commit()
    with pg_session_factory() as s:
        assert delete_key(s, user_id=uid) is True
        s.commit()
    with pg_session_factory() as s:
        assert delete_key(s, user_id=uid) is False
        assert key_summary(s, user_id=uid) is None
        assert reveal_key(s, user_id=uid, master=m) is None


def test_a_row_moved_to_another_user_does_not_open(pg_session_factory):
    m = LocalMasterKey(os.urandom(32))
    a = _user(pg_session_factory, "a@umu.se")
    b = _user(pg_session_factory, "b@umu.se")
    with pg_session_factory() as s:
        save_key(s, user_id=a, plaintext=KEY1, status="working", master=m, now=T0)
        s.commit()
        s.execute(
            text("UPDATE user_api_keys SET user_id = :b WHERE user_id = :a"), {"a": a, "b": b}
        )
        s.commit()
    with pg_session_factory() as s, pytest.raises(InvalidTag):
        reveal_key(s, user_id=b, master=m)


def test_status_vocabulary_is_enforced(pg_session_factory):
    m = LocalMasterKey(os.urandom(32))
    uid = _user(pg_session_factory)
    with pg_session_factory() as s:
        save_key(s, user_id=uid, plaintext=KEY1, status="working", master=m, now=T0)
        s.commit()
        with pytest.raises(IntegrityError):
            s.execute(
                text("UPDATE user_api_keys SET status = 'broken' WHERE user_id = :u"), {"u": uid}
            )
            s.flush()


def test_deleting_the_user_deletes_the_key(pg_session_factory):
    m = LocalMasterKey(os.urandom(32))
    uid = _user(pg_session_factory)
    with pg_session_factory() as s:
        save_key(s, user_id=uid, plaintext=KEY1, status="working", master=m, now=T0)
        s.commit()
        s.execute(text("DELETE FROM users WHERE id = :u"), {"u": uid})
        s.commit()
        assert (
            s.scalar(text("SELECT count(*) FROM user_api_keys WHERE user_id = :u"), {"u": uid}) == 0
        )
