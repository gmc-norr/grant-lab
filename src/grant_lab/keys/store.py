"""Read and write `user_api_keys` (spec 2026-12-03, Part 1). Callers commit."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from grant_lab.db.models import UserApiKey
from grant_lab.keys.envelope import MasterKey, Sealed, open_sealed, seal


@dataclass(frozen=True)
class KeySummary:
    last4: str
    status: str
    checked_at: datetime
    updated_at: datetime


def key_aad(user_id: int) -> bytes:
    return f"user_api_keys:{user_id}".encode("ascii")


def save_key(
    session: Session,
    *,
    user_id: int,
    plaintext: str,
    status: str,
    master: MasterKey,
    now: datetime,
) -> int:
    """Insert or replace the user's key in one statement; return its new version.

    The version is a fresh number from `user_api_keys_version_seq`, on insert
    (the column default) and on replace (below), so it is never reused.
    """
    sealed = seal(plaintext, aad=key_aad(user_id), master=master)
    values: dict[str, Any] = {
        "user_id": user_id,
        "provider": "anthropic",
        "ciphertext": sealed.ciphertext,
        "nonce": sealed.nonce,
        "wrapped_data_key": sealed.wrapped_data_key,
        "kek_id": sealed.kek_id,
        "last4": plaintext[-4:],
        "status": status,
        "status_detail": None,
        "checked_at": now,
        "created_at": now,
        "updated_at": now,
    }
    insert = pg_insert(UserApiKey).values(**values)
    replace: dict[str, Any] = {
        k: insert.excluded[k] for k in values if k not in ("user_id", "created_at")
    }
    replace["version"] = func.nextval("user_api_keys_version_seq")
    stmt = insert.on_conflict_do_update(
        constraint="uq_user_api_keys_user_id", set_=replace
    ).returning(UserApiKey.version)
    return session.execute(stmt).scalar_one()


def delete_key(session: Session, *, user_id: int) -> bool:
    gone = session.execute(
        delete(UserApiKey).where(UserApiKey.user_id == user_id).returning(UserApiKey.id)
    ).first()
    return gone is not None


def key_summary(session: Session, *, user_id: int) -> KeySummary | None:
    row = session.execute(
        select(
            UserApiKey.last4, UserApiKey.status, UserApiKey.checked_at, UserApiKey.updated_at
        ).where(UserApiKey.user_id == user_id)
    ).one_or_none()
    return None if row is None else KeySummary(*row)


def reveal_key(session: Session, *, user_id: int, master: MasterKey) -> str | None:
    """The plaintext key, for the code that calls Anthropic. Never return it to a client."""
    row = session.scalar(select(UserApiKey).where(UserApiKey.user_id == user_id))
    if row is None:
        return None
    sealed = Sealed(
        bytes(row.ciphertext), bytes(row.nonce), bytes(row.wrapped_data_key), row.kek_id
    )
    return open_sealed(sealed, aad=key_aad(user_id), master=master)
