# Per-user keys, slice 1: saving keys — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A signed-in user can save, replace and delete their own Anthropic API key on the Settings page. The
key is checked with Anthropic, stored encrypted, and never shown again. Nothing uses the keys yet.

**Architecture:** A new package `grant_lab/keys/` holds three small units: `envelope.py` (AES-GCM envelope
encryption behind a `MasterKey` interface, with a local stand-in master key read from `API_KEY_KEK`),
`store.py` (the `user_api_keys` table's read/write functions) and `check.py` (the free `GET /v1/models`
check). Two routes on the existing `me` router (`PUT` and `DELETE /api/me/api-key`) and two new fields on
`GET /api/me/settings` expose it. The Settings page gets an "Anthropic API key" section.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 + Alembic (Postgres 16), `cryptography` (AESGCM),
`anthropic` 0.102 + `httpx.MockTransport` in tests, React 19 + Mantine + TanStack Query, vitest.

**Spec:** `docs/superpowers/specs/2026-12-03-per-user-keys-hosted-ranking-design.md` (rev 2, `6f4198aa`),
Part 1 and build-order slice 1. Slice 1 deliberately leaves out: the pre-flight check, the error-to-status
mapping during ratings, the "Try again" button, the hourly re-check, and the first-save cost estimate.
Those belong to slice 4 (rating), where something uses the key.

## Global Constraints

- No real Anthropic call anywhere in tests. Every check goes through `httpx.MockTransport` or a fake checker
  on `app.state.key_checker`.
- The plaintext key must never appear in a log record, an API response, an error message, or any DB column.
- A 422 from FastAPI echoes the rejected input (`web/api/errors.py`, `json_safe_detail`). So the request
  model for the key has **no** pydantic length or pattern constraint; all checks are in the handler, with
  messages that never contain the input.
- The `API_KEY_KEK` value must never be printed, logged or put into an exception message.
- Never `cat`, `tail` or print any `.env` file. Never edit `.env` in this plan.
- New tests that build an app use the `make_app` or `test_client_factory` fixture, never a bare
  `TestClient(create_app())`.
- Commit titles name the change. End every commit message with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `cd` into the worktree at the start of every shell command (`cd $W && …`). The shell's working
  directory resets between calls.
- Never `ruff format` a directory; format the files you changed by name.
- Mutation checks: back up with `cp`, restore with `cp`, confirm with `cmp`, run with
  `PYTHONDONTWRITEBYTECODE=1`. Never read an exit code through `| tail`.
- Do not merge, push or deploy. The user decides.

---

### Task 0: Worktree and baseline

**Files:** none changed.

- [ ] **Step 1: Create the worktree from local master**

```bash
cd /home/parlar_ai/dev/grant-lab && git check-ignore -q .worktrees && git worktree add .worktrees/per-user-keys-s1 -b feat/per-user-keys-s1 master && git -C .worktrees/per-user-keys-s1 log --oneline -1
```

Expected: the last line names the spec revision commit, `6f4198aa docs(spec): profile handover needs…`, or
a later commit on local master. Write that sha down as `BASE`.

From here on `W=/home/parlar_ai/dev/grant-lab/.worktrees/per-user-keys-s1`.

- [ ] **Step 2: Install frontend packages** (a fresh worktree has none)

```bash
cd $W && . "$HOME/.nvm/nvm.sh" && nvm use 22 >/dev/null && pnpm -C frontend install --frozen-lockfile
```

- [ ] **Step 3: Measure the base**

```bash
cd $W && uv run pytest -n 16 --dist loadfile -q 2>&1 | tail -3 ; echo "exit=${PIPESTATUS[0]}"
cd $W && pnpm -C frontend test 2>&1 | tail -5
```

Record the backend pass count, and check `0 skipped`, `0 xfailed`, `exit=0`. Record the frontend test count.
Later tasks state test counts as **deltas** against these numbers. Do not copy a total from anywhere else.

---

### Task 1: Envelope encryption and the stand-in master key

**Files:**
- Create: `src/grant_lab/keys/__init__.py` (empty docstring module)
- Create: `src/grant_lab/keys/envelope.py`
- Modify: `src/grant_lab/config.py` (one new field, after `anthropic_api_key`)
- Modify: `.env.example` (regenerated, not hand-edited)
- Test: `tests/test_keys_envelope.py`

**Interfaces:**
- Produces:
  - `class MasterKey(Protocol)`: attribute `kek_id: str`; `wrap(data_key: bytes) -> bytes`; `unwrap(blob: bytes) -> bytes`
  - `class LocalMasterKey(secret: bytes)`, which implements `MasterKey`
  - `build_master_key(value: str | None) -> LocalMasterKey | None`
  - `@dataclass(frozen=True) class Sealed(ciphertext: bytes, nonce: bytes, wrapped_data_key: bytes, kek_id: str)`
  - `seal(plaintext: str, *, aad: bytes, master: MasterKey) -> Sealed`
  - `open_sealed(sealed: Sealed, *, aad: bytes, master: MasterKey) -> str`
  - `class WrongMasterKey(Exception)`
  - `Settings.api_key_kek: str | None` (env `API_KEY_KEK`)

- [ ] **Step 1: Write the failing tests**

`tests/test_keys_envelope.py`:

```python
import base64
import os

import pytest
from cryptography.exceptions import InvalidTag

from grant_lab.keys.envelope import (
    LocalMasterKey,
    Sealed,
    WrongMasterKey,
    build_master_key,
    open_sealed,
    seal,
)

KEY = "sk-ant-api03-" + "A" * 40 + "wxyz"


def _master() -> LocalMasterKey:
    return LocalMasterKey(os.urandom(32))


def test_round_trip():
    m = _master()
    s = seal(KEY, aad=b"user_api_keys:1", master=m)
    assert open_sealed(s, aad=b"user_api_keys:1", master=m) == KEY


def test_no_stored_part_contains_the_plaintext_and_each_seal_differs():
    m = _master()
    a = seal(KEY, aad=b"x", master=m)
    b = seal(KEY, aad=b"x", master=m)
    for part in (a.ciphertext, a.nonce, a.wrapped_data_key, a.kek_id.encode()):
        assert KEY.encode() not in part
    assert a.ciphertext != b.ciphertext
    assert a.wrapped_data_key != b.wrapped_data_key


def test_a_sealed_key_is_bound_to_its_aad():
    m = _master()
    s = seal(KEY, aad=b"user_api_keys:1", master=m)
    with pytest.raises(InvalidTag):
        open_sealed(s, aad=b"user_api_keys:2", master=m)


def test_another_master_key_is_refused_by_id():
    s = seal(KEY, aad=b"x", master=_master())
    with pytest.raises(WrongMasterKey):
        open_sealed(s, aad=b"x", master=_master())


def test_a_forged_kek_id_still_fails_to_unwrap():
    s = seal(KEY, aad=b"x", master=_master())
    other = _master()
    forged = Sealed(s.ciphertext, s.nonce, s.wrapped_data_key, other.kek_id)
    with pytest.raises(InvalidTag):
        open_sealed(forged, aad=b"x", master=other)


def test_master_key_needs_32_bytes_and_hides_its_secret():
    with pytest.raises(ValueError):
        LocalMasterKey(b"\x00" * 31)
    secret = os.urandom(32)
    m = LocalMasterKey(secret)
    assert secret.hex() not in repr(m)
    assert m.kek_id.startswith("local:")


def test_build_master_key():
    assert build_master_key(None) is None
    assert build_master_key("") is None
    good = base64.urlsafe_b64encode(os.urandom(32)).decode()
    assert isinstance(build_master_key(good), LocalMasterKey)
    bad = base64.urlsafe_b64encode(os.urandom(16)).decode()
    with pytest.raises(ValueError) as e:
        build_master_key(bad)
    assert bad not in str(e.value)
    with pytest.raises(ValueError) as e:
        build_master_key("not base64 !!")
    assert "not base64" not in str(e.value)
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd $W && uv run pytest tests/test_keys_envelope.py -q`
Expected: collection error, `ModuleNotFoundError: No module named 'grant_lab.keys'`.

- [ ] **Step 3: Write the module**

`src/grant_lab/keys/__init__.py`:

```python
"""Users' own provider API keys: encryption, storage, checking (spec 2026-12-03, Part 1)."""
```

`src/grant_lab/keys/envelope.py`:

```python
"""Envelope encryption for users' API keys (spec 2026-12-03, Part 1).

Each key is encrypted with its own random 256-bit data key (AES-GCM). The data
key is wrapped by a master key. In production the master key lives in Azure Key
Vault and never leaves it: `wrap`/`unwrap` become vault calls. Until then,
`LocalMasterKey` stands in, holding a 32-byte secret from API_KEY_KEK. Both sit
behind the same two-method `MasterKey` interface, so the swap touches nothing
else.

The `aad` (associated data) binds a ciphertext to its row's owner: a key copied
onto another user's row does not decrypt.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
from dataclasses import dataclass
from typing import Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_WRAP_AAD = b"grant-lab wrap v1"


class MasterKey(Protocol):
    kek_id: str

    def wrap(self, data_key: bytes) -> bytes: ...

    def unwrap(self, blob: bytes) -> bytes: ...


class WrongMasterKey(Exception):
    """The stored key was wrapped by a different master key than the one loaded."""


class LocalMasterKey:
    """Stand-in for the vault's master key. Never prints its secret."""

    def __init__(self, secret: bytes) -> None:
        if len(secret) != 32:
            raise ValueError("a master key must be exactly 32 bytes")
        self._aead = AESGCM(secret)
        # An id, not the key: a one-way hash under a fixed label, cut to 16 hex.
        digest = hashlib.sha256(b"grant-lab kek-id v1\x00" + secret).hexdigest()
        self.kek_id = "local:" + digest[:16]

    def __repr__(self) -> str:
        return f"LocalMasterKey(kek_id={self.kek_id!r})"

    def wrap(self, data_key: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._aead.encrypt(nonce, data_key, _WRAP_AAD)

    def unwrap(self, blob: bytes) -> bytes:
        return self._aead.decrypt(blob[:12], blob[12:], _WRAP_AAD)


def build_master_key(value: str | None) -> LocalMasterKey | None:
    """API_KEY_KEK -> master key. Unset or empty means key storage is off.

    Raises ValueError for a malformed value WITHOUT echoing it: the value is a
    secret, and this message reaches the startup log.
    """
    if not value:
        return None
    try:
        raw = base64.urlsafe_b64decode(value.encode("ascii"))
    except (binascii.Error, ValueError, UnicodeEncodeError):
        raise ValueError("API_KEY_KEK is set but is not urlsafe base64") from None
    if len(raw) != 32:
        raise ValueError("API_KEY_KEK must decode to exactly 32 bytes")
    return LocalMasterKey(raw)


@dataclass(frozen=True)
class Sealed:
    ciphertext: bytes
    nonce: bytes
    wrapped_data_key: bytes
    kek_id: str


def seal(plaintext: str, *, aad: bytes, master: MasterKey) -> Sealed:
    data_key = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    ciphertext = AESGCM(data_key).encrypt(nonce, plaintext.encode("utf-8"), aad)
    return Sealed(ciphertext, nonce, master.wrap(data_key), master.kek_id)


def open_sealed(sealed: Sealed, *, aad: bytes, master: MasterKey) -> str:
    if sealed.kek_id != master.kek_id:
        raise WrongMasterKey(f"stored under {sealed.kek_id}, loaded {master.kek_id}")
    data_key = master.unwrap(sealed.wrapped_data_key)
    return AESGCM(data_key).decrypt(sealed.nonce, sealed.ciphertext, aad).decode("utf-8")
```

- [ ] **Step 4: Run the tests**

Run: `cd $W && uv run pytest tests/test_keys_envelope.py -q`
Expected: `7 passed`.

- [ ] **Step 5: Add the setting**

In `src/grant_lab/config.py`, directly after the line
`anthropic_api_key: str | None = Field(default=None, alias="ANTHROPIC_API_KEY")`, add:

```python
    api_key_kek: str | None = Field(
        default=None,
        alias="API_KEY_KEK",
        description=(
            "Master key that wraps users' saved API keys: urlsafe base64 of 32 random bytes. "
            "Unset = users cannot save keys. Changing it makes every saved key unreadable, so "
            "users would have to save theirs again. Make one with: python -c \"import base64,"
            "secrets;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())\". "
            "Replaced by Azure Key Vault in the Azure move."
        ),
    )
```

No pydantic validator: a pydantic error message would print the input value. `build_master_key` checks it
at startup instead (Task 4 wires it).

- [ ] **Step 6: Regenerate `.env.example` and run its test**

```bash
cd $W && uv run python scripts/gen_env_example.py && git diff --stat .env.example && uv run pytest tests/test_env_example.py -q
```

Expected: `.env.example` changes by a few lines naming `API_KEY_KEK` with an empty default; the test passes.

- [ ] **Step 7: Commit**

```bash
cd $W && uv run ruff check src/grant_lab/keys tests/test_keys_envelope.py src/grant_lab/config.py && uv run ruff format src/grant_lab/keys/__init__.py src/grant_lab/keys/envelope.py tests/test_keys_envelope.py src/grant_lab/config.py && git add src/grant_lab/keys tests/test_keys_envelope.py src/grant_lab/config.py .env.example && git commit -q -m "feat(keys): envelope-encrypt users' API keys under a stand-in master key

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: The `user_api_keys` table and its store

**Files:**
- Modify: `src/grant_lab/db/models/identity.py` (new class `UserApiKey`)
- Modify: `src/grant_lab/db/models/__init__.py` (export `UserApiKey`)
- Create: `alembic/versions/0086_user_api_keys.py`
- Create: `src/grant_lab/keys/store.py`
- Modify: `docs/ARCHITECTURE.md` (regenerated)
- Test: `tests/test_keys_store.py`

**Interfaces:**
- Consumes: `seal`, `open_sealed`, `Sealed`, `MasterKey` from Task 1.
- Produces:
  - `UserApiKey` model (columns below)
  - `KEY_STATUSES = ("working", "rejected", "out_of_credit", "spend_limit")`
  - `@dataclass(frozen=True) class KeySummary(last4: str, status: str, checked_at: datetime, updated_at: datetime)`
  - `save_key(session, *, user_id: int, plaintext: str, status: str, master: MasterKey, now: datetime) -> int` (returns the new `version`; caller commits)
  - `delete_key(session, *, user_id: int) -> bool` (caller commits)
  - `key_summary(session, *, user_id: int) -> KeySummary | None`
  - `reveal_key(session, *, user_id: int, master: MasterKey) -> str | None` (used by slice 4's worker; tested now)

- [ ] **Step 1: Write the failing tests**

`tests/test_keys_store.py`:

```python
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
        assert save_key(s, user_id=uid, plaintext=KEY1, status="working", master=m, now=T0) == 1
        s.commit()
    with pg_session_factory() as s:
        assert reveal_key(s, user_id=uid, master=m) == KEY1
        summary = key_summary(s, user_id=uid)
    assert summary is not None
    assert (summary.last4, summary.status, summary.checked_at) == ("k1k1", "working", T0)


def test_replace_bumps_version_and_keeps_created_at(pg_session_factory):
    m = LocalMasterKey(os.urandom(32))
    uid = _user(pg_session_factory)
    with pg_session_factory() as s:
        save_key(s, user_id=uid, plaintext=KEY1, status="working", master=m, now=T0)
        s.commit()
    with pg_session_factory() as s:
        created = s.scalar(select(UserApiKey.created_at).where(UserApiKey.user_id == uid))
        later = T0 + timedelta(hours=1)
        assert save_key(s, user_id=uid, plaintext=KEY2, status="out_of_credit", master=m, now=later) == 2
        s.commit()
    with pg_session_factory() as s:
        row = s.scalar(select(UserApiKey).where(UserApiKey.user_id == uid))
        assert (row.version, row.status, row.last4, row.created_at) == (2, "out_of_credit", "k2k2", created)
        assert reveal_key(s, user_id=uid, master=m) == KEY2


def test_no_column_holds_the_plaintext(pg_session_factory):
    m = LocalMasterKey(os.urandom(32))
    uid = _user(pg_session_factory)
    with pg_session_factory() as s:
        save_key(s, user_id=uid, plaintext=KEY1, status="working", master=m, now=T0)
        s.commit()
    with pg_session_factory() as s:
        # Every column, cast to text, straight from Postgres: not the ORM's view.
        row = s.execute(text("SELECT * FROM user_api_keys WHERE user_id = :u"), {"u": uid}).mappings().one()
    assert row  # the gate below must see a real row, not an empty result
    body = KEY1[len("sk-ant-api03-"):-4]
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
        s.execute(text("UPDATE user_api_keys SET user_id = :b WHERE user_id = :a"), {"a": a, "b": b})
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
            s.execute(text("UPDATE user_api_keys SET status = 'broken' WHERE user_id = :u"), {"u": uid})
            s.flush()


def test_deleting_the_user_deletes_the_key(pg_session_factory):
    m = LocalMasterKey(os.urandom(32))
    uid = _user(pg_session_factory)
    with pg_session_factory() as s:
        save_key(s, user_id=uid, plaintext=KEY1, status="working", master=m, now=T0)
        s.commit()
        s.execute(text("DELETE FROM users WHERE id = :u"), {"u": uid})
        s.commit()
        assert s.scalar(text("SELECT count(*) FROM user_api_keys WHERE user_id = :u"), {"u": uid}) == 0
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd $W && uv run pytest tests/test_keys_store.py -q`
Expected: `ImportError: cannot import name 'UserApiKey'`.

- [ ] **Step 3: Add the model**

In `src/grant_lab/db/models/identity.py`, add any of `LargeBinary`, `UniqueConstraint`, `ForeignKey`,
`Integer`, `String`, `Text`, `BigInteger`, `CheckConstraint`, `DateTime`, `func`, `text` that are not already
in its `from sqlalchemy import (...)` list. Then add at the end of the file:

```python
KEY_STATUSES = ("working", "rejected", "out_of_credit", "spend_limit")


class UserApiKey(Base):
    """A user's own provider API key, envelope-encrypted (spec 2026-12-03, Part 1).

    Never holds the plaintext. Write-only: no API route returns more than `last4`.
    `version` goes up by one on every replace, so a later slice can tell which key
    an error belongs to. `aad` for the ciphertext is "user_api_keys:<user_id>"
    (keys/store.py), which binds it to this row's owner.
    """

    __tablename__ = "user_api_keys"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_user_api_keys_user_id"),
        CheckConstraint("provider IN ('anthropic')", name="ck_user_api_keys_provider"),
        CheckConstraint(
            "status IN ('working', 'rejected', 'out_of_credit', 'spend_limit')",
            name="ck_user_api_keys_status",
        ),
        CheckConstraint("version >= 1", name="ck_user_api_keys_version_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'anthropic'"))
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    wrapped_data_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    kek_id: Mapped[str] = mapped_column(Text, nullable=False)
    last4: Mapped[str] = mapped_column(String(4), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    status_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
```

In `src/grant_lab/db/models/__init__.py`, change the identity import to
`from grant_lab.db.models.identity import (\n    User,\n    UserApiKey,\n)` and add `"UserApiKey",` to
`__all__` in alphabetical place (directly after `"User",`).

- [ ] **Step 4: Add the migration**

`alembic/versions/0086_user_api_keys.py`:

```python
"""user_api_keys: users' own provider API keys, envelope-encrypted

Revision ID: 0086
Revises: 0085

Spec docs/superpowers/specs/2026-12-03-per-user-keys-hosted-ranking-design.md,
Part 1. One row per user. The plaintext is never stored: `ciphertext` is
AES-GCM under a per-row data key, and `wrapped_data_key` is that data key
wrapped by the master key named in `kek_id`.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_api_keys",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.Text(), nullable=False, server_default=sa.text("'anthropic'")),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("nonce", sa.LargeBinary(), nullable=False),
        sa.Column("wrapped_data_key", sa.LargeBinary(), nullable=False),
        sa.Column("kek_id", sa.Text(), nullable=False),
        sa.Column("last4", sa.String(4), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("status_detail", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("user_id", name="uq_user_api_keys_user_id"),
        sa.CheckConstraint("provider IN ('anthropic')", name="ck_user_api_keys_provider"),
        sa.CheckConstraint(
            "status IN ('working', 'rejected', 'out_of_credit', 'spend_limit')",
            name="ck_user_api_keys_status",
        ),
        sa.CheckConstraint("version >= 1", name="ck_user_api_keys_version_positive"),
    )


def downgrade() -> None:
    op.drop_table("user_api_keys")
```

- [ ] **Step 5: Write the store**

`src/grant_lab/keys/store.py`:

```python
"""Read and write `user_api_keys` (spec 2026-12-03, Part 1). Callers commit."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select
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
    """Insert or replace the user's key in one statement; return its new version."""
    sealed = seal(plaintext, aad=key_aad(user_id), master=master)
    values = {
        "user_id": user_id,
        "provider": "anthropic",
        "version": 1,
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
    stmt = pg_insert(UserApiKey).values(**values)
    replace = {k: stmt.excluded[k] for k in values if k not in ("user_id", "version", "created_at")}
    replace["version"] = UserApiKey.version + 1
    stmt = stmt.on_conflict_do_update(
        constraint="uq_user_api_keys_user_id", set_=replace
    ).returning(UserApiKey.version)
    return session.execute(stmt).scalar_one()


def delete_key(session: Session, *, user_id: int) -> bool:
    result = session.execute(delete(UserApiKey).where(UserApiKey.user_id == user_id))
    return (result.rowcount or 0) > 0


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
    sealed = Sealed(bytes(row.ciphertext), bytes(row.nonce), bytes(row.wrapped_data_key), row.kek_id)
    return open_sealed(sealed, aad=key_aad(user_id), master=master)
```

- [ ] **Step 6: Run the tests**

Run: `cd $W && uv run pytest tests/test_keys_store.py -q`
Expected: `7 passed`. (The `pg_session_factory` fixture migrates to head, so it runs 0086.)

- [ ] **Step 7: Regenerate the architecture map and run its gates**

```bash
cd $W && uv run python scripts/gen_architecture.py && git diff --stat docs/ARCHITECTURE.md && uv run pytest tests/architecture -q
```

Expected: `docs/ARCHITECTURE.md` gains the `user_api_keys` table, its FK (`users`, CASCADE) and its status
vocabulary; all architecture tests pass. If a migration-numbering or migration test fails, read its message;
do not loosen the test.

- [ ] **Step 8: Commit**

```bash
cd $W && uv run ruff check src/grant_lab/keys src/grant_lab/db/models alembic/versions/0086_user_api_keys.py tests/test_keys_store.py && uv run ruff format src/grant_lab/keys/store.py src/grant_lab/db/models/identity.py src/grant_lab/db/models/__init__.py alembic/versions/0086_user_api_keys.py tests/test_keys_store.py && git add src/grant_lab/keys/store.py src/grant_lab/db/models/identity.py src/grant_lab/db/models/__init__.py alembic/versions/0086_user_api_keys.py tests/test_keys_store.py docs/ARCHITECTURE.md && git commit -q -m "feat(keys): user_api_keys table and store, one encrypted key per user

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Checking a key with Anthropic

**Files:**
- Create: `src/grant_lab/keys/check.py`
- Test: `tests/test_keys_check.py`

**Interfaces:**
- Produces: `CheckOutcome = Literal["working", "out_of_credit", "rejected", "unavailable"]` and
  `check_key(api_key: str, *, http_client: httpx.Client | None = None, timeout: float = 10.0) -> CheckOutcome`

- [ ] **Step 1: Write the failing tests**

`tests/test_keys_check.py`:

```python
import logging

import httpx
import pytest

from grant_lab.keys.check import check_key

KEY = "sk-ant-api03-" + "D" * 40 + "chk1"
MODELS = {
    "data": [
        {
            "type": "model",
            "id": "claude-haiku-5-5",
            "display_name": "Claude Haiku 5.5",
            "created_at": "2026-01-01T00:00:00Z",
        }
    ],
    "has_more": False,
    "first_id": "claude-haiku-5-5",
    "last_id": "claude-haiku-5-5",
}


def _err(status: int, etype: str) -> httpx.Response:
    return httpx.Response(
        status, json={"type": "error", "error": {"type": etype, "message": "nope"}}
    )


def _client(handler) -> tuple[httpx.Client, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return httpx.Client(transport=httpx.MockTransport(wrapped)), seen


def test_working_key_sends_one_free_models_request():
    client, seen = _client(lambda r: httpx.Response(200, json=MODELS))
    assert check_key(KEY, http_client=client) == "working"
    assert len(seen) == 1
    assert (seen[0].method, seen[0].url.path) == ("GET", "/v1/models")
    assert seen[0].headers["x-api-key"] == KEY


@pytest.mark.parametrize(
    ("status", "etype", "outcome"),
    [
        (401, "authentication_error", "rejected"),
        (403, "permission_error", "rejected"),
        (402, "billing_error", "out_of_credit"),
        (429, "rate_limit_error", "unavailable"),
        (500, "api_error", "unavailable"),
        (529, "overloaded_error", "unavailable"),
    ],
)
def test_status_mapping_and_no_retry(status, etype, outcome):
    client, seen = _client(lambda r: _err(status, etype))
    assert check_key(KEY, http_client=client) == outcome
    assert len(seen) == 1  # max_retries=0: a check never fires twice


def test_network_failure_is_unavailable():
    def boom(request):
        raise httpx.ConnectError("down", request=request)

    client, _ = _client(boom)
    assert check_key(KEY, http_client=client) == "unavailable"


def test_the_key_never_reaches_a_log(caplog):
    caplog.set_level(logging.DEBUG)
    for handler in (
        lambda r: httpx.Response(200, json=MODELS),
        lambda r: _err(401, "authentication_error"),
        lambda r: _err(500, "api_error"),
    ):
        client, _ = _client(handler)
        check_key(KEY, http_client=client)
    assert caplog.records  # the gate must see records, or it proves nothing
    text = "\n".join(r.getMessage() + repr(r.__dict__) for r in caplog.records)
    assert KEY not in text
    assert KEY[13:-4] not in text
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd $W && uv run pytest tests/test_keys_check.py -q`
Expected: `ModuleNotFoundError: No module named 'grant_lab.keys.check'`.

- [ ] **Step 3: Write the checker**

`src/grant_lab/keys/check.py`:

```python
"""Is this API key accepted? One free `GET /v1/models` (spec 2026-12-03, Part 1).

It proves the key is accepted. It does NOT prove the account has credit: only a
real rating shows that (claude-api skill, shared/api-sign-in.md). A 402 here is
still a valid key, so it is saved as `out_of_credit`, not refused.

Logs carry the error TYPE and HTTP status only. Never the key, and never the
exception text.
"""

from __future__ import annotations

import logging
from typing import Literal

import anthropic
import httpx

_logger = logging.getLogger(__name__)

CheckOutcome = Literal["working", "out_of_credit", "rejected", "unavailable"]


def check_key(
    api_key: str, *, http_client: httpx.Client | None = None, timeout: float = 10.0
) -> CheckOutcome:
    client = anthropic.Anthropic(
        api_key=api_key, max_retries=0, timeout=timeout, http_client=http_client
    )
    try:
        client.models.list(limit=1)
    except anthropic.APIStatusError as e:
        if e.status_code in (401, 403):
            return "rejected"
        if e.status_code == 402:
            return "out_of_credit"
        _logger.warning(
            "api_key.check_unavailable",
            extra={"event": "api_key_check_unavailable", "status": e.status_code},
        )
        return "unavailable"
    except anthropic.APIError as e:
        _logger.warning(
            "api_key.check_unavailable",
            extra={"event": "api_key_check_unavailable", "error_type": type(e).__name__},
        )
        return "unavailable"
    finally:
        client.close()
    return "working"
```

- [ ] **Step 4: Run the tests**

Run: `cd $W && uv run pytest tests/test_keys_check.py -q`
Expected: `9 passed`.

- [ ] **Step 5: Prove the log gate bites** (a gate that only saw good input is not a gate)

```bash
cd $W && cp src/grant_lab/keys/check.py /tmp/check.py.bak && \
python3 - <<'EOF'
import pathlib
p = pathlib.Path("src/grant_lab/keys/check.py")
s = p.read_text()
s = s.replace('    try:\n        client.models.list(limit=1)', '    _logger.warning("checking %s", api_key)\n    try:\n        client.models.list(limit=1)', 1)
p.write_text(s)
EOF
PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_keys_check.py::test_the_key_never_reaches_a_log -q -p no:cacheprovider; echo "mutant exit=$?"
cp /tmp/check.py.bak src/grant_lab/keys/check.py && cmp /tmp/check.py.bak src/grant_lab/keys/check.py && echo restored
```

Expected: `mutant exit=1` (the test fails on the leak), then `restored`. Write both lines into the commit
message body.

- [ ] **Step 6: Commit**

```bash
cd $W && uv run ruff check src/grant_lab/keys/check.py tests/test_keys_check.py && uv run ruff format src/grant_lab/keys/check.py tests/test_keys_check.py && git add src/grant_lab/keys/check.py tests/test_keys_check.py && git commit -q -m "feat(keys): check a key with Anthropic's free model list, never logging it

Mutation: logging the key turns test_the_key_never_reaches_a_log red (exit 1); restored, cmp clean.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: The API — save, replace, delete, and the settings read-model

**Files:**
- Modify: `src/grant_lab/main.py` (wire `key_master` and `key_checker` onto `app.state`)
- Modify: `src/grant_lab/web/api/me.py` (two fields on `AccountSettingsOut`, two routes)
- Modify: `tests/architecture/app_routes.txt` (regenerated) and `_BASELINE_SIZE` in `tests/architecture/test_route_surface.py`
- Test: `tests/test_api_me_api_key.py`

**Interfaces:**
- Consumes: `build_master_key` (Task 1), `save_key`, `delete_key`, `key_summary`, `KeySummary` (Task 2), `check_key`, `CheckOutcome` (Task 3).
- Produces (OpenAPI, consumed by Task 6):
  - `PUT /api/me/api-key`, body `{api_key: string}` → `ApiKeyOut {last4, status, checked_at, updated_at}`
  - `DELETE /api/me/api-key` → `ApiKeyDeleteOut {deleted: boolean}`
  - `AccountSettingsOut.api_key: ApiKeyOut | null` and `AccountSettingsOut.api_key_storage_enabled: boolean`
  - `app.state.key_master: MasterKey | None`, `app.state.key_checker: Callable[[str], CheckOutcome]`

- [ ] **Step 1: Write the failing tests**

`tests/test_api_me_api_key.py`:

```python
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
        assert db.scalar(select(UserApiKey.version).where(UserApiKey.user_id == uid)) == 1


def test_replace_bumps_version(monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory):
    app = _app(monkeypatch, pg_url, make_app)
    app.state.key_checker = FakeChecker()
    client, uid = _client(app, pg_session_factory, test_client_factory)
    assert client.put("/api/me/api-key", json={"api_key": KEY}).status_code == 200
    r = client.put("/api/me/api-key", json={"api_key": KEY2})
    assert r.status_code == 200 and r.json()["last4"] == "api2"
    with pg_session_factory() as db:
        assert db.scalar(select(UserApiKey.version).where(UserApiKey.user_id == uid)) == 2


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
    for bad in ("hello", "sk-ant-short", "sk-ant-" + "x" * 1000, "sk-ant-api03-" + "G" * 30 + " space"):
        r = client.put("/api/me/api-key", json={"api_key": bad})
        assert r.status_code == 400, bad
        assert bad not in r.text and bad[:20] not in r.text
    assert checker.calls == []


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
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd $W && uv run pytest tests/test_api_me_api_key.py -q`
Expected: failures with 404 / 405 on `/api/me/api-key` and a `KeyError: 'api_key_storage_enabled'`.

- [ ] **Step 3: Wire `app.state` in `main.py`**

Add the imports with the other `grant_lab` imports:

```python
from grant_lab.keys.check import check_key
from grant_lab.keys.envelope import build_master_key
```

Directly after the statement that starts `app.state.email_limiter = SlidingWindowLimiter(` (it ends with
`name="email"\n    )`), add:

```python
    # Users' own API keys (spec 2026-12-03, Part 1). None = API_KEY_KEK unset:
    # the Settings page says key storage is not set up, and saving refuses.
    # A malformed API_KEY_KEK stops startup with a message that never echoes it.
    app.state.key_master = build_master_key(settings.api_key_kek)
    # The one door to Anthropic for the key check; tests replace it with a fake.
    app.state.key_checker = check_key
```

- [ ] **Step 4: Add the read-model fields and the routes in `web/api/me.py`**

Add imports at the top (merge with existing lines; `datetime` and `re` are new):

```python
import re
from datetime import UTC, datetime

from grant_lab.keys.store import delete_key, key_summary, save_key
```

Add, directly above `class AccountSettingsOut(BaseModel):`:

```python
class ApiKeyOut(BaseModel):
    """What anyone may ever see of a saved key: its last four characters."""

    last4: str
    status: str
    checked_at: datetime
    updated_at: datetime
```

Add two fields at the end of `AccountSettingsOut`:

```python
    api_key: ApiKeyOut | None = None
    api_key_storage_enabled: bool = False
```

In `get_settings`, inside the existing `with sf() as session:` block, after the `profile_out = [...]`
statement, add:

```python
        key = key_summary(session, user_id=user.id)
```

and add these two arguments to the `AccountSettingsOut(...)` call at the end of `get_settings`:

```python
        api_key=None if key is None else ApiKeyOut(**vars(key)),
        api_key_storage_enabled=request.app.state.key_master is not None,
```

`KeySummary` is a frozen dataclass without `__slots__`, so `vars(key)` gives its four fields.

At the end of the file, add the routes:

```python
# Attempt-limit key prefix for PUT /me/api-key, on the same per-user limiter as
# POST /me/password (5 per 15 minutes). Each save makes one outbound call to
# Anthropic, so this also bounds how hard a session can make us call out.
_API_KEY_LIMIT_PREFIX = "me-api-key:"

# Shape only. The real test is Anthropic's answer. The cap of 300 keeps a huge
# paste from reaching the network.
_KEY_SHAPE = re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,300}")


class ApiKeyIn(BaseModel):
    # No length or pattern constraint HERE, on purpose: a 422 echoes the
    # rejected input in its body (web/api/errors.py, json_safe_detail), and this
    # input is a secret. The handler checks it and answers without echoing.
    api_key: str


class ApiKeyDeleteOut(BaseModel):
    deleted: bool


@router.put("/me/api-key", response_model=ApiKeyOut)
def save_api_key(
    request: Request,
    body: ApiKeyIn,
    user: User = Depends(get_current_user),  # noqa: B008
):
    master = request.app.state.key_master
    if master is None:
        raise HTTPException(status_code=400, detail="Key storage is not set up on this server.")
    key = body.api_key.strip()
    if not _KEY_SHAPE.fullmatch(key):
        raise HTTPException(
            status_code=400,
            detail="That doesn't look like an Anthropic API key. It should start with sk-ant-.",
        )
    if not request.app.state.email_limiter.allow(f"{_API_KEY_LIMIT_PREFIX}{user.id}"):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again in 15 minutes.")
    outcome = request.app.state.key_checker(key)
    if outcome == "rejected":
        raise HTTPException(status_code=400, detail="Anthropic did not accept this key.")
    if outcome == "unavailable":
        raise HTTPException(
            status_code=400,
            detail="Couldn't reach Anthropic to check the key. Nothing was saved. Try again.",
        )
    with request.app.state.session_factory() as session:
        save_key(
            session,
            user_id=user.id,
            plaintext=key,
            status=outcome,
            master=master,
            now=datetime.now(UTC),
        )
        session.commit()
        summary = key_summary(session, user_id=user.id)
    assert summary is not None  # just written in this session
    return ApiKeyOut(**vars(summary))


@router.delete("/me/api-key", response_model=ApiKeyDeleteOut)
def delete_api_key(request: Request, user: User = Depends(get_current_user)):  # noqa: B008
    with request.app.state.session_factory() as session:
        deleted = delete_key(session, user_id=user.id)
        session.commit()
    return ApiKeyDeleteOut(deleted=deleted)
```

- [ ] **Step 5: Run the tests**

Run: `cd $W && uv run pytest tests/test_api_me_api_key.py tests/test_api_me_password.py -q`
Expected: `9 passed` from the new file and the password file still all green.

- [ ] **Step 6: Update the route baseline** (one new path: `/api/me/api-key`)

Run the regeneration command written in the comment above `_BASELINE` in
`tests/architecture/test_route_surface.py`, from `$W`. Then:

```bash
cd $W && git diff tests/architecture/app_routes.txt
```

Expected: exactly one added line, `/api/me/api-key`, and nothing removed. Change `_BASELINE_SIZE = 51` to
`_BASELINE_SIZE = 52`, and add one line to the comment's history above it:
`# 2026-12-04, per-user keys slice 1: 51 -> 52 (+/api/me/api-key).`
If the diff shows anything else, stop and find out why.

- [ ] **Step 7: Run the architecture and auth gates**

Run: `cd $W && uv run pytest tests/architecture tests/test_api_me_api_key.py -q`
Expected: all pass. If `test_auth_allowlist.py` fails, it lists routes that skip auth: these routes use
`get_current_user`, so read its message before changing anything.

- [ ] **Step 8: Commit**

```bash
cd $W && uv run ruff check src/grant_lab/main.py src/grant_lab/web/api/me.py tests/test_api_me_api_key.py && uv run ruff format src/grant_lab/web/api/me.py tests/test_api_me_api_key.py && git add src/grant_lab/main.py src/grant_lab/web/api/me.py tests/test_api_me_api_key.py tests/architecture/app_routes.txt tests/architecture/test_route_surface.py && git commit -q -m "feat(keys): save, replace and delete your own API key at /api/me/api-key

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

(Format `main.py` only if `ruff format --check src/grant_lab/main.py` says it needs it; do not reformat
unrelated code.)

---

### Task 5: Contract test — the key is write-only and never leaks

**Files:**
- Test: `tests/test_api_key_never_leaks.py`

**Interfaces:**
- Consumes: the routes and `app.state` from Task 4.

This is spec contract tests 1 and 6 as far as slice 1 can reach (no ratings exist yet). It walks the
**whole** route table, not a hand-picked list.

- [ ] **Step 1: Write the test**

`tests/test_api_key_never_leaks.py`:

```python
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

from grant_lab.auth.session_cookie import SessionSigner
from grant_lab.db.models import User

KEY = "sk-ant-api03-" + "Hq7" * 15 + "lk42"
NEEDLES = (KEY, KEY[13:-4], KEY[20:40])


def _found(blob: str) -> list[str]:
    return [n for n in NEEDLES if n in blob]


def test_a_saved_key_never_comes_back(monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory, caplog):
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
        row = s.execute(text("SELECT * FROM user_api_keys WHERE user_id = :u"), {"u": uid}).mappings().one()
    for name, value in row.items():
        blob = bytes(value) if isinstance(value, bytes | memoryview) else str(value).encode()
        assert not any(n.encode() in blob for n in NEEDLES), name

    # The logs, including every record's extra fields.
    assert caplog.records
    logged = "\n".join(rec.getMessage() + repr(rec.__dict__) for rec in caplog.records)
    assert _found(logged) == []
```

- [ ] **Step 2: Run it**

Run: `cd $W && uv run pytest tests/test_api_key_never_leaks.py -q`
Expected: `1 passed`. If a GET route errors with 500 because the fake id `1` is odd, the test still checks
the body; only a found needle fails it.

- [ ] **Step 3: Prove it bites, two ways**

Mutation B, the logs: log the key in `save_api_key`.
Mutation C, the DB: write the key into the `status_detail` text column. (`last4` is a 4-character column,
so it cannot hold a whole key; a response-side mutation is already covered by Task 4's tests.)

```bash
cd $W && cp src/grant_lab/web/api/me.py /tmp/me.py.bak && \
python3 - <<'EOF'
import pathlib
p = pathlib.Path("src/grant_lab/web/api/me.py")
s = p.read_text()
s = s.replace('    key = body.api_key.strip()\n', '    key = body.api_key.strip()\n    _logger.info("saving key %s", key)\n', 1)
p.write_text(s)
EOF
PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_api_key_never_leaks.py -q -p no:cacheprovider; echo "mutant B exit=$?"
cp /tmp/me.py.bak src/grant_lab/web/api/me.py && cmp /tmp/me.py.bak src/grant_lab/web/api/me.py && echo restored
```

```bash
cd $W && cp src/grant_lab/keys/store.py /tmp/store.py.bak && \
python3 - <<'EOF'
import pathlib
p = pathlib.Path("src/grant_lab/keys/store.py")
s = p.read_text()
s = s.replace('"last4": plaintext[-4:],', '"last4": plaintext[-4:],\n        "status_detail": plaintext,', 1)
s = s.replace('        "status_detail": None,\n', '', 1)
p.write_text(s)
EOF
PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_api_key_never_leaks.py -q -p no:cacheprovider; echo "mutant C exit=$?"
cp /tmp/store.py.bak src/grant_lab/keys/store.py && cmp /tmp/store.py.bak src/grant_lab/keys/store.py && echo restored
```

Expected: `mutant B exit=1` and `mutant C exit=1` (mutant C writes the key into a column), each followed by
`restored`. If either mutant exits 0, the gate is hollow: stop and fix the test, not the code.

- [ ] **Step 4: Commit**

```bash
cd $W && uv run ruff check tests/test_api_key_never_leaks.py && uv run ruff format tests/test_api_key_never_leaks.py && git add tests/test_api_key_never_leaks.py && git commit -q -m "test(keys): a saved key never comes back through any GET route, log or column

Mutations: logging the key (exit 1) and storing it in status_detail (exit 1) both turn it red; restored, cmp clean.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: The Settings page section

**Files:**
- Modify: `frontend/src/api/schema.gen.ts` (regenerated)
- Modify: `frontend/src/api/account.ts` (two hooks)
- Modify: `frontend/src/routes/Settings.tsx` (new `ApiKeySection`)
- Test: `frontend/src/routes/Settings.test.tsx` (new cases; existing `SETTINGS` fixture gains the two fields)

**Interfaces:**
- Consumes: the OpenAPI shapes from Task 4.
- Produces: `useSaveApiKey()` (mutation, arg `string`), `useDeleteApiKey()` (mutation, no arg).

- [ ] **Step 1: Regenerate the API types**

```bash
cd $W && . "$HOME/.nvm/nvm.sh" && nvm use 22 >/dev/null && EMBEDDING_MODEL=bge-m3 bash scripts/gen_openapi_types.sh && git diff --stat frontend/src/api/schema.gen.ts
```

Expected: `schema.gen.ts` gains `ApiKeyOut`, `ApiKeyIn`, `ApiKeyDeleteOut`, the `/api/me/api-key` path, and
the two new `AccountSettingsOut` fields. (`EMBEDDING_MODEL=bge-m3` keeps a warning line out of stdout; see the
script's own notes.)

- [ ] **Step 2: Write the failing tests**

In `frontend/src/routes/Settings.test.tsx`, add `api_key: null, api_key_storage_enabled: true,` to the
`SETTINGS` object. Then append:

```tsx
const SAVED = {
  last4: "ab12", status: "working",
  checked_at: "2026-12-04T09:00:00Z", updated_at: "2026-12-04T09:00:00Z",
};

it("saves a key, clears the field, and never shows more than the last four", async () => {
  mockGet();
  const put = vi.spyOn(clientMod.api, "PUT").mockResolvedValue({ data: SAVED, error: undefined } as never);
  renderWithProviders(<Settings />);
  const input = await screen.findByLabelText(/your key/i);
  fireEvent.change(input, { target: { value: "sk-ant-api03-SECRETSECRETSECRETSECRETab12" } });
  fireEvent.click(screen.getByRole("button", { name: /check and save key/i }));
  await waitFor(() =>
    expect(put).toHaveBeenCalledWith("/api/me/api-key", {
      body: { api_key: "sk-ant-api03-SECRETSECRETSECRETSECRETab12" },
    }),
  );
  await waitFor(() => expect(input).toHaveValue(""));
  expect(document.body.textContent).not.toContain("SECRETSECRET");
});

it("shows a saved key as last four with Replace and Delete", async () => {
  mockGet({ ...SETTINGS, api_key: SAVED });
  renderWithProviders(<Settings />);
  expect(await screen.findByText(/sk-ant-…ab12/)).toBeInTheDocument();
  expect(screen.getByText(/working/i)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /replace key/i })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /delete key/i })).toBeInTheDocument();
  expect(screen.queryByLabelText(/your key/i)).toBeNull();
});

it("deletes a key after confirming", async () => {
  mockGet({ ...SETTINGS, api_key: SAVED });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const del = vi.spyOn(clientMod.api, "DELETE").mockResolvedValue({ data: { deleted: true }, error: undefined } as never);
  renderWithProviders(<Settings />);
  fireEvent.click(await screen.findByRole("button", { name: /delete key/i }));
  await waitFor(() => expect(del).toHaveBeenCalledWith("/api/me/api-key", {}));
});

it("shows the server's refusal and keeps what was typed", async () => {
  mockGet();
  vi.spyOn(clientMod.api, "PUT").mockResolvedValue({
    error: { error: { code: "bad_request", message: "Anthropic did not accept this key." } },
  } as never);
  renderWithProviders(<Settings />);
  const input = await screen.findByLabelText(/your key/i);
  fireEvent.change(input, { target: { value: "sk-ant-api03-wrongwrongwrongwrongwrong" } });
  fireEvent.click(screen.getByRole("button", { name: /check and save key/i }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Anthropic did not accept this key.");
  expect(input).toHaveValue("sk-ant-api03-wrongwrongwrongwrongwrong");
});

it("says so when the server cannot store keys", async () => {
  mockGet({ ...SETTINGS, api_key_storage_enabled: false });
  renderWithProviders(<Settings />);
  expect(await screen.findByText(/isn't set up on this server/i)).toBeInTheDocument();
  expect(screen.queryByLabelText(/your key/i)).toBeNull();
});

it("tells the user to set a spend limit on a separate workspace", async () => {
  mockGet();
  renderWithProviders(<Settings />);
  expect(await screen.findByText(/spend limit/i)).toHaveTextContent(/workspace/i);
});
```

- [ ] **Step 3: Run them and see them fail**

Run: `cd $W && pnpm -C frontend exec vitest run src/routes/Settings.test.tsx`
Expected: the six new tests fail (no "Your key" field, no buttons); the old ones still pass.

- [ ] **Step 4: Add the hooks**

Append to `frontend/src/api/account.ts`:

```ts
export type ApiKeySummary = components["schemas"]["ApiKeyOut"];

export function useSaveApiKey() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (api_key: string) =>
      unwrap(await api.PUT("/api/me/api-key", { body: { api_key } })),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["me-settings"] }),
  });
}

export function useDeleteApiKey() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => unwrap(await api.DELETE("/api/me/api-key", {})),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["me-settings"] }),
  });
}
```

- [ ] **Step 5: Add the section**

In `frontend/src/routes/Settings.tsx`, extend the `../api/account` import with `useDeleteApiKey`,
`useSaveApiKey`, and the type import with `ApiKeySummary`. In `SettingsForm`, add the section directly after
`<NameSection … />`:

```tsx
      <ApiKeySection summary={data.api_key ?? null} storageEnabled={data.api_key_storage_enabled} />
```

Add the component at the end of the file:

```tsx
const KEY_STATUS_LABEL: Record<string, string> = {
  working: "working",
  rejected: "not accepted by Anthropic",
  out_of_credit: "out of credit",
  spend_limit: "spend limit reached",
};

function ApiKeySection({
  summary,
  storageEnabled,
}: {
  summary: ApiKeySummary | null;
  storageEnabled: boolean;
}) {
  const [value, setValue] = useState("");
  const [replacing, setReplacing] = useState(false);
  const save = useSaveApiKey();
  const remove = useDeleteApiKey();
  const showForm = !summary || replacing;
  return (
    <SectionCard title="Anthropic API key">
      <Stack gap="sm">
        <Text size="sm">
          Matching runs on your own Anthropic API key, so you pay for your own matching. After you
          save it, the key is stored encrypted and is never shown again, to anyone.
        </Text>
        <Text size="sm" c="dimmed">
          Tip: in the Anthropic Console, make a separate workspace for this app, set a monthly spend
          limit on that workspace, and create the key inside it. Spend limits apply to a workspace,
          not to a single key.
        </Text>
        {!storageEnabled ? (
          <Text role="status">Saving keys isn't set up on this server yet. Ask an admin.</Text>
        ) : (
          <>
            {summary && (
              <Text>
                Saved key: <Code>sk-ant-…{summary.last4}</Code> ·{" "}
                {KEY_STATUS_LABEL[summary.status] ?? summary.status} · checked{" "}
                {new Date(summary.checked_at).toLocaleDateString()}
              </Text>
            )}
            {showForm ? (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  save.mutate(value, {
                    onSuccess: () => {
                      setValue("");
                      setReplacing(false);
                    },
                  });
                }}
              >
                <Stack gap="sm">
                  <PasswordInput
                    label={summary ? "Your new key" : "Your key"}
                    placeholder="sk-ant-…"
                    autoComplete="off"
                    value={value}
                    onChange={(e) => setValue(e.currentTarget.value)}
                  />
                  <Group gap="sm">
                    <Button type="submit" disabled={save.isPending || value.trim() === ""}>
                      {save.isPending ? "Checking…" : "Check and save key"}
                    </Button>
                    {summary && (
                      <Button
                        variant="default"
                        onClick={() => {
                          setReplacing(false);
                          setValue("");
                        }}
                      >
                        Cancel
                      </Button>
                    )}
                  </Group>
                </Stack>
              </form>
            ) : (
              <Group gap="sm">
                <Button variant="default" onClick={() => setReplacing(true)}>
                  Replace key
                </Button>
                <Button
                  color="red"
                  variant="light"
                  disabled={remove.isPending}
                  onClick={() => {
                    if (window.confirm("Delete your saved Anthropic key?")) remove.mutate();
                  }}
                >
                  Delete key
                </Button>
              </Group>
            )}
            {save.isError && (
              <Text role="alert" c="red" size="sm">
                {apiErrorMessage(save.error, "Couldn't save the key. Please try again.")}
              </Text>
            )}
            {remove.isError && (
              <Text role="alert" c="red" size="sm">
                {apiErrorMessage(remove.error, "Couldn't delete the key. Please try again.")}
              </Text>
            )}
          </>
        )}
      </Stack>
    </SectionCard>
  );
}
```

- [ ] **Step 6: Run the frontend checks**

```bash
cd $W && pnpm -C frontend exec vitest run src/routes/Settings.test.tsx src/api/account.test.tsx && pnpm -C frontend exec tsc --noEmit -p . && pnpm -C frontend run lint
```

Expected: all Settings tests pass (old + 6 new), `tsc` has 0 errors, lint is clean.

- [ ] **Step 7: Look at it in a browser**

Follow `reference_spa_visual_check` (the SPA visual-check recipe in memory) against a **dev** app in this
worktree, never port 8000 and never the live app. Check: no key → field + advice; save with a fake checker is
not possible in dev, so check the refusal path ("Anthropic did not accept this key.") with a made-up
`sk-ant-…` key. That one check sends one free `GET /v1/models` with a fake key; it costs nothing, but
**ask the user before running it**, because it is a real network call to Anthropic. If they say no, skip it
and say so in the hand-back.

- [ ] **Step 8: Commit**

```bash
cd $W && git add frontend/src/api/schema.gen.ts frontend/src/api/account.ts frontend/src/routes/Settings.tsx frontend/src/routes/Settings.test.tsx && git commit -q -m "feat(settings): add, replace and delete your Anthropic API key on the Settings page

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Whole-suite check and hand-back

**Files:** possibly `coverage-floors.json` (only if the floor script asks for a new package entry).

- [ ] **Step 1: Full backend suite**

```bash
cd $W && uv run pytest -n 16 --dist loadfile -q 2>&1 | tail -3 ; echo "exit=${PIPESTATUS[0]}"
```

Expected: `exit=0`, `0 skipped`, `0 xfailed`, and the pass count = Task 0's count **+ 33**
(envelope 7, store 7, check 9, API 9, leak 1). If the delta differs, count the new tests with
`uv run pytest --collect-only -q tests/test_keys_envelope.py tests/test_keys_store.py tests/test_keys_check.py tests/test_api_me_api_key.py tests/test_api_key_never_leaks.py | tail -1`
and explain the difference; never adjust the number to fit.

- [ ] **Step 2: Types and lint**

```bash
cd $W && uv run mypy && uv run ruff check src tests
```

Expected: mypy 0 errors; ruff clean.

- [ ] **Step 3: Coverage floors** (README "Tests and checks")

```bash
cd $W && uv run pytest -n 16 --dist loadfile --cov --cov-report=json:coverage.json -q 2>&1 | tail -2
cd $W && uv run python scripts/check_coverage_floors.py --section backend --report coverage.json; echo "exit=$?"
cd $W && pnpm -C frontend run test:coverage >/dev/null && uv run python scripts/check_coverage_floors.py --section frontend --report frontend/coverage/coverage-summary.json; echo "exit=$?"
```

Expected: both `exit=0`. If the backend check names `grant_lab.keys` as a package without a floor, add it
with the script's `--update` mode as README describes and commit `coverage-floors.json` with the title
`chore(coverage): add a floor for grant_lab.keys`.

- [ ] **Step 4: Hand back to the user**

Report, in plain words: what was built, the test delta measured in Step 1, the two mutation results, and
what the user must do to use it:

1. Make a master key (prints a new random value; it is not read from anywhere):
   `python -c "import base64,secrets;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"`
2. Add it to `.env` as `API_KEY_KEK=<value>` themselves, and keep a copy somewhere safe: losing it makes
   saved keys unreadable.

Do not merge, push or deploy. The branch is `feat/per-user-keys-s1` in `.worktrees/per-user-keys-s1`.
```
