# Per-user keys, slice 3: handing a profile over is an offer, and a profile can be made by hand — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Handing a profile to someone else becomes an offer that the recipient accepts or declines;
nothing about the profile changes until they accept. A user can also create a profile by hand, with no
drafting job, so it can be edited at once and needs no Anthropic key.

**Architecture:** One new table, `profile_handover_offers`, holds offers (open, accepted, declined,
withdrawn), with at most one open offer per profile. The owner's two new routes (`POST` and `DELETE
/api/profiles/{id}/offer`) gate on `_profile_for_edit`. The recipient's two new routes (`POST
/api/profile-offers/{id}/accept` and `…/decline`) are authorized by the open offer addressed to them.
Accept runs the same one-transaction ownership move the old `PUT /api/profiles/{id}/owner` ran, and that
route is removed. `POST /api/profiles` gains `fill: "draft" | "by_hand"`; `by_hand` creates the profile
without a bootstrap job. The profile page's Ownership card sends and withdraws offers; the Profiles page
lists offers for you with Accept and Decline; the Create page asks how to fill the profile in.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 + Alembic (Postgres 16), pytest + testcontainers,
React 19 + Mantine + TanStack Query, vitest.

**Spec:** `docs/superpowers/specs/2026-12-03-per-user-keys-hosted-ranking-design.md` (rev 2, `6f4198aa`),
Part 3 ("No key yet" and "Handing a profile over"), contract test 10, the ownership half of contract
test 3, and build-order slice 3. Slices 1 (keys) and 2 (funders) are merged on local master at `af47e901`.

**Revision 2 (2026-12-07), after an outside review.** Six findings, all checked against the code and
applied: a profile can be renamed (new Task 3b, and a box in Task 6), so a recipient told "Rename yours,
then accept" can do it; Withdraw names the offer it means (Task 2); the page, not the disappearing card,
navigates after Accept (Task 5); the accept-lock test checks WHICH statement waits (Task 3); the two old
ProfileDetail tests are updated (Task 5); `git add` no longer names removed paths, and the counts are
corrected (the deleted backend file holds 16 tests, not 15).

**Where this plan departs from the spec's wording, and why** (each is the user's to overrule):

1. **No money sentence on the offer yet.** The spec's offer text says "its matching is paid from your
   Anthropic key: about $X to rate its open calls, then about $Y a month", and "matching will pause until
   you add a key". After this slice, matching still runs on the app's own setup (local model plus the
   app-wide key); owners' keys are first used in slice 4. Shipped now, both sentences would be false. The
   offer says "If you accept, you become its owner." Slice 4, which starts paying and builds the cost
   estimate, adds the money sentence and the no-key sentence to this card.
2. **No "Add your Anthropic key in Settings to start matching" line yet,** for the same reason. Slice 4
   owns the banners.
3. **"Draft from my publications and text" is not gated on a key yet.** Drafting runs on the local model
   until slice 5 moves it to Haiku. Gating it now would take a free, working feature away from keyless
   users for no reason. The by-hand path ships now; slice 5 gates drafting on a working key.
4. **An offer to the profile's current owner is refused** with the same generic 400 as an unknown or
   inactive recipient. The old one-step transfer allowed a "self-transfer" (a no-op); an offer to yourself
   has no meaning, and the table forbids it.
5. **The sender sees the latest offer's state on the profile page** ("Offered to …", "… declined your
   offer.", "Your offer to … was withdrawn."). "Accepted" shows as the profile moving to the new owner:
   after an accept the old owner can no longer edit the profile, so the Ownership card is not theirs to
   see.
6. **A name clash no longer leaks anything to the sender.** The old transfer refused a recipient who
   already owned an active profile with the same name, with a generic 400. That was an oracle, blunted
   but not closed (gate 11 in `tests/test_api_profile_name_privacy.py` says so). Now the offer never
   checks names; the clash is told only to the recipient, at Accept, and the offer stays open. Gate 11 is
   rewritten to pin the closed version.
7. **A profile can be renamed from its Edit page.** The spec tells a recipient with a name clash to
   rename theirs and accept, but nothing could rename a profile: `PUT /api/profiles/{id}` had no name
   field and the Edit page had no name box. Task 3b adds an optional `name` to that route; Task 6 adds a
   "Profile name" box. The name is part of the rank fingerprint (`profiles/fingerprint.py`) and of the
   ranking prompt, so a rename re-rates the profile's calls, as any edit to a ranked field already does.

**Carried into slice 4 (not changed here):** Accept writes `profiles.created_by`, which fires the
`onupdate` on `profiles.updated_at`. The freshness rule's legacy arm reads `updated_at`, so a handover
makes that profile's legacy-stamped pairs due again. Today's transfer does exactly the same, and in this
slice those re-ratings are free. In slice 4 they would be paid by the new owner. Slice 4 must decide
whether that is wanted (live on 2026-12-04: 17 of 843 rankings were legacy-stamped).

## Global Constraints

- **An offer moves nothing.** Until Accept, `profiles.created_by`, `profile_viewers`, `subscriptions` and
  every user's `default_profile_id` are exactly as before the offer.
- One open offer per profile. A second offer while one is open is a 409, `"this profile already has an
  open offer"`.
- The refusal for an unknown, inactive or current-owner recipient is ONE generic 400, `"could not offer
  profile"`, byte-for-byte the same body for all three. The offer route never checks profile names.
- A name clash is told only to the recipient, at Accept: 409, `"You already own a profile with this name.
  Rename yours, then accept."` The offer stays open, and the recipient can rename theirs (Task 3b) and
  accept the SAME offer.
- Withdraw names its offer: `DELETE /api/profiles/{id}/offer?offer_id=…`. 404 `"offer not found"` for
  an id that is not an offer on this profile; 409 `"this offer is no longer open"` for a closed one. It
  never takes back an offer other than the one named.
- Lock order everywhere: the PROFILE row first (`SELECT … FOR UPDATE`), then the offer row. The owner's
  routes get the profile lock from `_profile_for_edit`; the recipient's from `_open_offer_for_recipient`.
- Owner-or-admin for offer and withdraw, through `web/api/profiles.py::_profile_for_edit` (a viewer gets
  403, someone who cannot read the profile gets 404). Only the offer's recipient may accept or decline;
  anyone else gets 404 `"offer not found"`.
- Sharing for viewing is unchanged.
- No Anthropic or Ollama network call anywhere in tests.
- New tests that build an app use the `make_app` or `test_client_factory` fixture, never a bare
  `TestClient(create_app())`. Exception, kept from the file being ported: the concurrency tests in
  `tests/test_api_profile_transfer_concurrency.py` use a bare `TestClient(app)` with NO `with`, on an app
  from `make_app`, because an entered lifespan serializes the threads.
- `docs/ARCHITECTURE.md` is generated. Regenerate with `uv run python scripts/gen_architecture.py` in the
  same commit as any model or route change, and never hand-edit it.
- `frontend/src/api/schema.gen.ts` is generated. Never hand-edit it.
- Commit titles name the change. End every commit message with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `cd` into the worktree at the start of every shell command (`cd $W && …`). The shell's working directory
  resets between calls.
- Never `ruff format` a directory; format the files you changed by name.
- Never use `-n auto`; the fast suite is `uv run pytest -n 16 --dist loadfile`.
- Mutation checks: back up with `cp`, restore with `cp`, confirm with `cmp`, run with
  `PYTHONDONTWRITEBYTECODE=1`. Never read an exit code through `| tail`.
- Never `cat`, `tail` or print any `.env` file.
- Do not merge, push or deploy. The user decides.

---

### Task 0: Worktree and baseline

**Files:** none changed.

- [ ] **Step 1: Create the worktree from local master**

```bash
cd /home/parlar_ai/dev/grant-lab && git check-ignore -q .worktrees && git worktree add .worktrees/per-user-keys-s3 -b feat/per-user-keys-s3 master && git -C .worktrees/per-user-keys-s3 log --oneline -1
```

Expected: the commit that adds this plan, or a later commit on local master. Write that sha down as `BASE`.

From here on `W=/home/parlar_ai/dev/grant-lab/.worktrees/per-user-keys-s3`.

- [ ] **Step 2: Install frontend packages** (a fresh worktree has none)

```bash
cd $W && . "$HOME/.nvm/nvm.sh" && nvm use 22 >/dev/null && pnpm -C frontend install --frozen-lockfile
```

- [ ] **Step 3: Measure the base**

```bash
cd $W && uv run pytest -n 16 --dist loadfile -q 2>&1 | tail -3 ; echo "exit=${PIPESTATUS[0]}"
cd $W && pnpm -C frontend test 2>&1 | tail -5
```

Record the backend pass count, and check `0 skipped`, `0 xfailed`, `exit=0`. Record the frontend test
count. Later tasks state test counts as **deltas** against these numbers. Do not copy a total from
anywhere else.

---

### Task 1: The `profile_handover_offers` table

**Files:**
- Modify: `src/grant_lab/db/models/profiles.py` (new class after `ProfileExcludedSource`)
- Modify: `src/grant_lab/db/models/__init__.py` (export it)
- Create: `alembic/versions/0088_profile_handover_offers.py`
- Create: `tests/test_profile_handover_offers_table.py`
- Modify: `docs/ARCHITECTURE.md` (regenerated)

**Interfaces:**
- Produces: `grant_lab.db.models.ProfileHandoverOffer` with columns `id`, `profile_id`, `from_user_id`,
  `to_user_id`, `offered_by_user_id` (nullable), `keep_read_access` (bool), `status`
  (`'open' | 'accepted' | 'declined' | 'withdrawn'`), `created_at`, `resolved_at` (nullable; set exactly
  when `status != 'open'`).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_profile_handover_offers_table.py`:

```python
"""profile_handover_offers: one open offer per profile, never to yourself, and
`resolved_at` set exactly when the offer is closed (per-user keys slice 3)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from grant_lab.db.models import Profile, ProfileHandoverOffer, ProfileKind, User


def _world(sf) -> tuple[int, int, int, int]:
    """A profile owned by `a`, and two other users `b` and `c`."""
    with sf() as s:
        a = User(status="active", email="a@umu.se", session_epoch=0)
        b = User(status="active", email="b@umu.se", session_epoch=0)
        c = User(status="active", email="c@umu.se", session_epoch=0)
        s.add_all([a, b, c])
        s.flush()
        p = Profile(
            name="P",
            kind=ProfileKind.ORGANIZATIONAL_UNIT,
            description="",
            structured={},
            created_by=a.id,
            visibility="private",
        )
        s.add(p)
        s.commit()
        return p.id, a.id, b.id, c.id


def _add(sf, **kw) -> None:
    with sf() as s:
        s.add(ProfileHandoverOffer(**kw))
        s.commit()


def test_one_open_offer_per_profile(pg_session_factory):
    pid, a, b, c = _world(pg_session_factory)
    _add(pg_session_factory, profile_id=pid, from_user_id=a, to_user_id=b)
    with pytest.raises(IntegrityError):
        _add(pg_session_factory, profile_id=pid, from_user_id=a, to_user_id=c)


def test_closed_offers_do_not_block_a_new_one(pg_session_factory):
    pid, a, b, c = _world(pg_session_factory)
    now = datetime.now(UTC)
    for status in ("accepted", "declined", "withdrawn"):
        _add(
            pg_session_factory,
            profile_id=pid,
            from_user_id=a,
            to_user_id=b,
            status=status,
            resolved_at=now,
        )
    _add(pg_session_factory, profile_id=pid, from_user_id=a, to_user_id=c)
    with pg_session_factory() as s:
        assert s.scalar(select(func.count()).select_from(ProfileHandoverOffer)) == 4


def test_an_offer_to_yourself_is_refused(pg_session_factory):
    pid, a, _b, _c = _world(pg_session_factory)
    with pytest.raises(IntegrityError):
        _add(pg_session_factory, profile_id=pid, from_user_id=a, to_user_id=a)


@pytest.mark.parametrize(("status", "with_resolved_at"), [("open", True), ("declined", False)])
def test_resolved_at_is_set_exactly_when_the_offer_is_closed(
    pg_session_factory, status, with_resolved_at
):
    pid, a, b, _c = _world(pg_session_factory)
    with pytest.raises(IntegrityError):
        _add(
            pg_session_factory,
            profile_id=pid,
            from_user_id=a,
            to_user_id=b,
            status=status,
            resolved_at=datetime.now(UTC) if with_resolved_at else None,
        )


def test_an_unknown_status_is_refused(pg_session_factory):
    pid, a, b, _c = _world(pg_session_factory)
    with pytest.raises(IntegrityError):
        _add(
            pg_session_factory,
            profile_id=pid,
            from_user_id=a,
            to_user_id=b,
            status="pending",
            resolved_at=datetime.now(UTC),
        )
```

- [ ] **Step 2: Run them to see them fail**

```bash
cd $W && uv run pytest tests/test_profile_handover_offers_table.py -q 2>&1 | tail -3
```

Expected: collection error, `ImportError: cannot import name 'ProfileHandoverOffer'`.

- [ ] **Step 3: Add the model**

In `src/grant_lab/db/models/profiles.py`, after the `ProfileExcludedSource` class, add:

```python
class ProfileHandoverOffer(Base):
    """An owner's offer to hand one profile to another user.

    Per-user keys spec, Part 3 "Handing a profile over": ownership, and with it
    who pays for the profile's matching, moves only when the recipient
    accepts. While an offer is `open`, nothing about the profile changes.

    `from_user_id` is the owner when the offer was made: the person who keeps
    paying until it is accepted. `offered_by_user_id` is who clicked: the
    owner, or an admin acting for an owner who can no longer log in.

    At most one `open` offer per profile (the partial unique index). Every
    write to a row here first takes the PROFILE row's lock (web/api/profiles.py,
    `_profile_for_edit` and `_open_offer_for_recipient`), so an accept, a
    withdraw and a decline on one profile run one at a time.
    """

    __tablename__ = "profile_handover_offers"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open','accepted','declined','withdrawn')",
            name="ck_profile_handover_offers_status",
        ),
        CheckConstraint(
            "from_user_id <> to_user_id", name="ck_profile_handover_offers_not_to_self"
        ),
        CheckConstraint(
            "(status = 'open') = (resolved_at IS NULL)",
            name="ck_profile_handover_offers_resolved_at",
        ),
        Index("ix_profile_handover_offers_profile_id", "profile_id"),
        Index(
            "uq_profile_handover_offers_one_open",
            "profile_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index(
            "ix_profile_handover_offers_open_by_recipient",
            "to_user_id",
            postgresql_where=text("status = 'open'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    profile_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    from_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    to_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    offered_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    keep_read_access: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default="open", server_default=text("'open'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
```

All names it uses (`BigInteger`, `Boolean`, `CheckConstraint`, `DateTime`, `ForeignKey`, `Index`, `Text`,
`func`, `text`, `Mapped`, `mapped_column`, `datetime`) are already imported at the top of that file.

In `src/grant_lab/db/models/__init__.py`, add `ProfileHandoverOffer` to the `from
grant_lab.db.models.profiles import (…)` list (after `ProfileExcludedSource`) and to `__all__` (in
alphabetical place, after `"ProfileExcludedSource"`).

- [ ] **Step 4: Add the migration**

Create `alembic/versions/0088_profile_handover_offers.py`:

```python
"""profile_handover_offers: handing a profile over is an offer

Revision ID: 0088
Revises: 0087

Spec docs/superpowers/specs/2026-12-03-per-user-keys-hosted-ranking-design.md,
Part 3 "Handing a profile over". Ownership moves only when the recipient
accepts; until then the offer is a row here and nothing else changes.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "profile_handover_offers",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "profile_id",
            sa.BigInteger(),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "from_user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "to_user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "offered_by_user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "keep_read_access", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'open'")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('open','accepted','declined','withdrawn')",
            name="ck_profile_handover_offers_status",
        ),
        sa.CheckConstraint(
            "from_user_id <> to_user_id", name="ck_profile_handover_offers_not_to_self"
        ),
        sa.CheckConstraint(
            "(status = 'open') = (resolved_at IS NULL)",
            name="ck_profile_handover_offers_resolved_at",
        ),
    )
    op.create_index(
        "ix_profile_handover_offers_profile_id", "profile_handover_offers", ["profile_id"]
    )
    op.create_index(
        "uq_profile_handover_offers_one_open",
        "profile_handover_offers",
        ["profile_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index(
        "ix_profile_handover_offers_open_by_recipient",
        "profile_handover_offers",
        ["to_user_id"],
        postgresql_where=sa.text("status = 'open'"),
    )


def downgrade() -> None:
    op.drop_table("profile_handover_offers")
```

- [ ] **Step 5: Run the new tests and the schema checks**

```bash
cd $W && uv run pytest tests/test_profile_handover_offers_table.py tests/test_schema_drift.py tests/test_alembic_v2_round_trip.py -q 2>&1 | tail -3
```

Expected: all pass (6 new tests). If `test_schema_drift.py` reports a difference, make the model and the
migration agree; never loosen the drift test.

- [ ] **Step 6: Mutation check — the partial index must be partial**

```bash
cd $W && cp alembic/versions/0088_profile_handover_offers.py /tmp/s3-0088.bak
```

In `alembic/versions/0088_profile_handover_offers.py`, delete the line
`postgresql_where=sa.text("status = 'open'"),` inside the `uq_profile_handover_offers_one_open` index only.

```bash
cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_profile_handover_offers_table.py -q -p no:cacheprovider > /tmp/s3-m1.log 2>&1; echo "exit=$?"; tail -3 /tmp/s3-m1.log
cd $W && cp /tmp/s3-0088.bak alembic/versions/0088_profile_handover_offers.py && cmp /tmp/s3-0088.bak alembic/versions/0088_profile_handover_offers.py && echo RESTORED
```

Expected: `exit=1`, with `test_closed_offers_do_not_block_a_new_one` failing. Then `RESTORED`.

- [ ] **Step 7: Regenerate the architecture map, lint, commit**

```bash
cd $W && uv run python scripts/gen_architecture.py && git diff --stat docs/ARCHITECTURE.md && uv run pytest tests/architecture -q 2>&1 | tail -2
cd $W && uv run ruff format src/grant_lab/db/models/profiles.py src/grant_lab/db/models/__init__.py alembic/versions/0088_profile_handover_offers.py tests/test_profile_handover_offers_table.py && uv run ruff check src tests alembic && uv run mypy
cd $W && git add src/grant_lab/db/models/profiles.py src/grant_lab/db/models/__init__.py alembic/versions/0088_profile_handover_offers.py tests/test_profile_handover_offers_table.py docs/ARCHITECTURE.md && git commit -m "feat(handover): a profile_handover_offers table, one open offer per profile

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

Backend delta for this task: **+6**.

---

### Task 2: The owner offers and withdraws; the profile page shows the offer

**Files:**
- Modify: `src/grant_lab/web/api/profiles.py`
- Modify: `tests/architecture/test_profile_access_single_source.py`
- Modify: `tests/architecture/app_routes.txt` (regenerated) and `tests/architecture/test_route_surface.py`
- Create: `tests/test_api_profile_handover.py`
- Modify: `docs/ARCHITECTURE.md` (regenerated, if it changes)

**Interfaces:**
- Consumes: `ProfileHandoverOffer` (Task 1).
- Produces:
  - `POST /api/profiles/{profile_id}/offer`, body `ProfileOfferIn {email: str, keep_read_access: bool = False}`,
    returns `ProfileOfferOut`.
  - `DELETE /api/profiles/{profile_id}/offer?offer_id={id}` (a required query parameter), returns
    `ProfileOfferOut` with `status: "withdrawn"`. 404 `"offer not found"` when the id is not an offer on
    this profile; 409 `"this offer is no longer open"` when it is closed.
  - `ProfileOfferOut {id: int, status: Literal["open","accepted","declined","withdrawn"], to_email: str, created_at: datetime}`.
  - `ProfileDetailOut.offer: ProfileOfferOut | None`.
  - Python names: `offer_profile`, `withdraw_profile_offer`, `_latest_offer_for_owner`, `ProfileOfferIn`,
    `ProfileOfferOut`, `_OFFER_REFUSED = "could not offer profile"`,
    `_OFFER_ALREADY_OPEN = "this profile already has an open offer"`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_api_profile_handover.py`:

```python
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
    r = client_for(actor_id).post(OFFER.format(pid), json={"email": email, "keep_read_access": keep})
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
            "defaults": sorted(
                s.scalars(select(User.id).where(User.default_profile_id == pid))
            ),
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
```

`DECLINE` and `ACCEPT` are unused until Task 3; keep them.

- [ ] **Step 2: Run them to see them fail**

```bash
cd $W && uv run pytest tests/test_api_profile_handover.py -q 2>&1 | tail -3
```

Expected: 10 failed (the route answers 404 `Not Found` or 405; `offer` is missing from the detail).

- [ ] **Step 3: Add the response model and the detail field**

In `src/grant_lab/web/api/profiles.py`:

1. Add `from datetime import UTC, datetime` to the standard-library imports at the top.
2. Add `ProfileHandoverOffer` to the `from grant_lab.db.models import (…)` list.
3. Directly above `class ProfilesListOut`, add:

```python
class ProfileOfferOut(BaseModel):
    """What the sender (the owner, or an admin) sees of a handover offer: to
    whom, when, and one of four words. Never WHY a recipient has not accepted:
    a name clash is told only to the recipient (per-user keys spec, Part 3,
    step 5). A Literal, so the generated TS type is the union."""

    # So Withdraw can name the offer the card SHOWS. Without it, a stale tab
    # took back whatever offer was open now (outside review 2026-12-07).
    id: int
    status: Literal["open", "accepted", "declined", "withdrawn"]
    to_email: str
    created_at: datetime
```

4. In `class ProfileDetailOut`, after `publications_fetched: int | None`, add:

```python
    # The newest handover offer, if the CURRENT owner sent it (see
    # _latest_offer_for_owner). None for anyone who cannot edit the profile.
    offer: ProfileOfferOut | None
```

5. Directly above `@router.get("/profiles", response_model=ProfilesListOut)` (the `list_profiles` route),
   add:

```python
def _latest_offer_for_owner(session, p: Profile) -> ProfileOfferOut | None:
    """The newest handover offer on `p`, if its current owner sent it.

    "Newest" is by id. An accepted offer moved ownership to its recipient, so
    its sender is no longer the owner and it never shows here: the new owner
    sees a clean card. A declined or withdrawn offer from the current owner
    stays visible until they send the next one.
    """
    row = session.execute(
        select(ProfileHandoverOffer, User.email)
        .join(User, User.id == ProfileHandoverOffer.to_user_id)
        .where(ProfileHandoverOffer.profile_id == p.id)
        .order_by(ProfileHandoverOffer.id.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    offer, to_email = row
    if offer.from_user_id != p.created_by:
        return None
    return ProfileOfferOut.model_validate(
        {
            "id": offer.id,
            "status": offer.status,
            "to_email": to_email,
            "created_at": offer.created_at,
        }
    )
```

6. In `get_profile`, inside the `with sf() as session:` block, after the `boot = {…}` if/else, add:

```python
        offer = _latest_offer_for_owner(session, p) if can_edit else None
```

and change the return to:

```python
    return ProfileDetailOut(
        **core,
        **flat,
        can_edit=can_edit,
        outgoing_lost_read=outgoing_lost_read,
        offer=offer,
        **boot,
    )
```

- [ ] **Step 4: Add the two owner routes**

In `src/grant_lab/web/api/profiles.py`, directly after the end of `transfer_profile_owner` (its final
`return ProfileTransferOut(…)` line), add:

```python
# --------------------------------------------------------------------------
# Handing a profile over: an OFFER the recipient accepts (per-user keys spec,
# Part 3; slice 3). The owner's two routes gate on _profile_for_edit. The
# recipient's two routes are authorized by the open offer addressed to them.
#
# Lock order, everywhere: the PROFILE row first (FOR UPDATE), then the offer.
# _profile_for_edit takes the profile lock for the owner's routes, and
# _open_offer_for_recipient takes it for the recipient's, so an accept, a
# withdraw and a decline on one profile run one at a time and cannot deadlock.
# --------------------------------------------------------------------------


class ProfileOfferIn(BaseModel):
    email: str
    keep_read_access: bool = False


_OFFER_REFUSED = "could not offer profile"
_OFFER_ALREADY_OPEN = "this profile already has an open offer"


@router.post("/profiles/{profile_id}/offer", response_model=ProfileOfferOut)
def offer_profile(
    request: Request,
    profile_id: int,
    body: ProfileOfferIn,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """Offer this profile to another user. NOTHING about the profile changes:
    the owner stays the owner, and keeps paying for its matching, until the
    recipient accepts (spec Part 3, steps 1-2).

    ONE generic 400 for an unknown, inactive or current-owner recipient, as the
    one-step transfer this replaces had: this route is not a directory of who
    has an account. No name check here. A name clash is the recipient's to
    resolve when they accept, so the sender learns nothing about the
    recipient's profiles (tests/test_api_profile_name_privacy.py, gate 11).
    """
    sf = request.app.state.session_factory
    try:
        with sf() as session:
            p = _profile_for_edit(session, profile_id=profile_id, user=user)
            email = (body.email or "").strip().lower()
            target = session.scalar(select(User).where(User.email == email)) if email else None
            if target is None or target.status != "active" or target.id == p.created_by:
                raise HTTPException(status_code=400, detail=_OFFER_REFUSED)
            already_open = session.scalar(
                select(ProfileHandoverOffer.id).where(
                    ProfileHandoverOffer.profile_id == p.id,
                    ProfileHandoverOffer.status == "open",
                )
            )
            if already_open is not None:
                raise HTTPException(status_code=409, detail=_OFFER_ALREADY_OPEN)
            offer = ProfileHandoverOffer(
                profile_id=p.id,
                from_user_id=p.created_by,
                to_user_id=target.id,
                offered_by_user_id=user.id,
                keep_read_access=body.keep_read_access,
            )
            session.add(offer)
            session.commit()
            session.refresh(offer)
            out = ProfileOfferOut.model_validate(
                {
                    "id": offer.id,
                    "status": offer.status,
                    "to_email": target.email,
                    "created_at": offer.created_at,
                }
            )
    except IntegrityError as e:
        # The partial unique index: a second open offer that got past the check
        # above. Unreachable while _profile_for_edit holds the row lock; kept so
        # a later change to that lock fails as a 409, not a 500.
        raise HTTPException(status_code=409, detail=_OFFER_ALREADY_OPEN) from e
    return out


@router.delete("/profiles/{profile_id}/offer", response_model=ProfileOfferOut)
def withdraw_profile_offer(
    request: Request,
    profile_id: int,
    offer_id: int,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """The owner (or an admin) takes back the offer the card shows.

    `offer_id` (a query parameter) names THAT offer. Without it, a tab still
    showing an offer withdrawn elsewhere took back whatever was open now,
    which could be a newer offer to someone else (outside review 2026-12-07).
    The offer is read after _profile_for_edit has locked the profile row, so
    this cannot interleave with an accept. 404 for an id that is not an offer
    on this profile; 409 for one that is no longer open. Nothing about the
    profile changes."""
    sf = request.app.state.session_factory
    with sf() as session:
        p = _profile_for_edit(session, profile_id=profile_id, user=user)
        offer = session.get(ProfileHandoverOffer, offer_id)
        if offer is None or offer.profile_id != p.id:
            raise HTTPException(status_code=404, detail="offer not found")
        if offer.status != "open":
            raise HTTPException(status_code=409, detail="this offer is no longer open")
        offer.status, offer.resolved_at = "withdrawn", datetime.now(UTC)
        to_email = session.scalar(select(User.email).where(User.id == offer.to_user_id))
        session.commit()
        out = ProfileOfferOut.model_validate(
            {
                "id": offer.id,
                "status": "withdrawn",
                "to_email": to_email,
                "created_at": offer.created_at,
            }
        )
    return out
```

7. In `_profile_for_edit`'s comment block (the list of routes that inherit the lock), add two lines
   directly under the `PUT  /profiles/{id}/funders/{slug}  set_profile_funder` line:

```python
    #   POST   /profiles/{id}/offer     offer_profile
    #   DELETE /profiles/{id}/offer     withdraw_profile_offer
```

- [ ] **Step 5: Pin the two routes in the profile-access gate**

In `tests/architecture/test_profile_access_single_source.py`:

1. In the `DELEGATION_PINS` dict, directly after the `"web/api/profiles.py::transfer_profile_owner":
   "_profile_for_edit",` entry, add:

```python
    # Handover as offer-and-accept (per-user keys slice 3, 2026-12-07). The
    # owner's two routes gate on _profile_for_edit like the other sharing
    # operations. The recipient's accept route is NOT pinned here: its caller
    # may not be able to read the profile yet, so its authority is the open
    # offer addressed to them, not the read rule.
    "web/api/profiles.py::offer_profile": "_profile_for_edit",
    "web/api/profiles.py::withdraw_profile_offer": "_profile_for_edit",
```

2. In `EXPECTED_DELEGATION_PINS`, add `"web/api/profiles.py::offer_profile",` and
   `"web/api/profiles.py::withdraw_profile_offer",`.

- [ ] **Step 6: Update the route baseline**

```bash
cd $W && DATABASE_URL=postgresql+psycopg://u:p@localhost:5999/nope SESSION_SECRET=test-secret-at-least-16-chars ALLOWED_EMAIL_DOMAINS=umu.se APP_BASE_URL=http://testserver SPA_MODE=disabled uv run python -c "from grant_lab.config import Settings; Settings.model_config['env_file'] = None; from grant_lab.main import create_app; print('\n'.join(sorted({r.path for r in create_app().routes})))" > tests/architecture/app_routes.txt && git diff tests/architecture/app_routes.txt
```

Expected diff: exactly one added line, `/api/profiles/{profile_id}/offer`. In
`tests/architecture/test_route_surface.py`, change `_BASELINE_SIZE = 54` to `_BASELINE_SIZE = 55`, and
add under the slice 2 comment line:

```python
# 2026-12-07, per-user keys slice 3, Task 2: 54 -> 55 (+/api/profiles/{profile_id}/offer).
```

- [ ] **Step 7: Run the tests**

```bash
cd $W && uv run pytest tests/test_api_profile_handover.py tests/architecture tests/test_api_profile_transfer.py tests/test_api_profile_detail.py -q 2>&1 | tail -3
```

Expected: all pass. The old transfer tests still pass (that route is removed in Task 3).

- [ ] **Step 8: Mutation checks**

Mutation A, an offer that moves ownership at once:

```bash
cd $W && cp src/grant_lab/web/api/profiles.py /tmp/s3-profiles.bak
```

In `offer_profile`, directly after `session.add(offer)`, add the line `p.created_by = target.id`.

```bash
cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_api_profile_handover.py -q -p no:cacheprovider -k "changes_nothing" > /tmp/s3-m2.log 2>&1; echo "exit=$?"; tail -3 /tmp/s3-m2.log
cd $W && cp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && cmp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && echo RESTORED
```

Expected: `exit=1`, then `RESTORED`.

Mutation B, an offer to the current owner let through: in `offer_profile`, delete
` or target.id == p.created_by` from the refusal condition.

```bash
cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_api_profile_handover.py -q -p no:cacheprovider -k "SAME_400" > /tmp/s3-m3.log 2>&1; echo "exit=$?"; tail -3 /tmp/s3-m3.log
cd $W && cp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && cmp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && echo RESTORED
```

Expected: `exit=1` (the database refuses the self-offer, which surfaces as a 409 or a 500, not the
generic 400), then `RESTORED`.

Mutation B2, a withdraw that ignores the offer it names (the stale-tab bug): in `withdraw_profile_offer`,
change `offer = session.get(ProfileHandoverOffer, offer_id)` to
`offer = session.scalar(select(ProfileHandoverOffer).where(ProfileHandoverOffer.profile_id == p.id, ProfileHandoverOffer.status == "open"))`.

```bash
cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_api_profile_handover.py -q -p no:cacheprovider -k "stale_withdraw" > /tmp/s3-m3b.log 2>&1; echo "exit=$?"; tail -3 /tmp/s3-m3b.log
cd $W && cp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && cmp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && echo RESTORED
```

Expected: `exit=1` (the stale click takes back Cat's offer and answers 200), then `RESTORED`.

- [ ] **Step 9: Regenerate, lint, commit**

```bash
cd $W && uv run python scripts/gen_architecture.py && git diff --stat docs/ARCHITECTURE.md
cd $W && uv run ruff format src/grant_lab/web/api/profiles.py tests/test_api_profile_handover.py tests/architecture/test_profile_access_single_source.py tests/architecture/test_route_surface.py && uv run ruff check src tests && uv run mypy
cd $W && git add src/grant_lab/web/api/profiles.py tests/test_api_profile_handover.py tests/architecture/test_profile_access_single_source.py tests/architecture/test_route_surface.py tests/architecture/app_routes.txt docs/ARCHITECTURE.md && git commit -m "feat(handover): the owner offers a profile and can withdraw it; an offer moves nothing

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

Backend delta for this task: **+14** (10 new tests, and 4 new cases from the two pins:
`test_pinned_function_still_exists` and `test_pinned_delegate_still_delegates` are parametrized over the
pin sets).

---

### Task 3: The recipient accepts or declines; the one-step transfer goes

**Files:**
- Modify: `src/grant_lab/web/api/profiles.py`
- Modify: `tests/test_api_profile_handover.py` (add the recipient tests)
- Delete: `tests/test_api_profile_transfer.py`
- Modify: `tests/test_api_profile_transfer_concurrency.py` (the three races, now on Accept)
- Modify: `tests/test_api_profile_name_privacy.py` (gate 11, closed)
- Modify: `tests/architecture/test_profile_access_single_source.py`
- Modify: `tests/architecture/app_routes.txt` (regenerated) and `tests/architecture/test_route_surface.py`
- Modify: `docs/ARCHITECTURE.md` (regenerated, if it changes)

**Interfaces:**
- Consumes: Task 2's routes, `ProfileOfferOut`, `_OFFER_*`.
- Produces:
  - `ProfilesListOut.incoming_offers: list[IncomingOfferOut]`, where
    `IncomingOfferOut {id: int, profile_id: int, profile_name: str, from_name: str, created_at: datetime}`.
  - `POST /api/profile-offers/{offer_id}/accept` → `OfferAcceptOut {profile_id: int, owner: ProfileViewerOut, outgoing_lost_read: bool}`.
  - `POST /api/profile-offers/{offer_id}/decline` → `OfferDeclineOut {id: int, status: "declined"}`.
  - `PUT /api/profiles/{profile_id}/owner`, `ProfileTransferIn`, `ProfileTransferOut` and
    `transfer_profile_owner` are removed.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_api_profile_handover.py`:

```python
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
    _user(sf, "bob@umu.se")
    stranger = _user(sf, "stranger@umu.se")
    admin = _user(sf, "admin@umu.se", admin=True)
    pid = _profile(sf, owner)
    offer_id = _offer(sf, client_for, owner, pid, "bob@umu.se")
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


def test_the_detail_payload_says_whether_the_owner_would_lose_read(
    pg_session_factory, client_for
):
    """Said BEFORE the act (D17), so the card can warn: true for a non-admin
    owner of a private, unshared profile; false for an admin owner."""
    sf = pg_session_factory
    owner = _user(sf, "owner@umu.se")
    admin = _user(sf, "admin@umu.se", admin=True)
    pid_owner = _profile(sf, owner, name="A")
    pid_admin = _profile(sf, admin, name="B")

    assert client_for(owner).get(f"/api/profiles/{pid_owner}").json()["outgoing_lost_read"] is True
    assert client_for(admin).get(f"/api/profiles/{pid_admin}").json()["outgoing_lost_read"] is False
```

- [ ] **Step 2: Rewrite gate 11 in `tests/test_api_profile_name_privacy.py`**

Replace the whole function `test_a_transfer_into_a_name_collision_does_not_500` with:

```python
def test_an_offer_into_a_name_collision_tells_the_sender_nothing(
    monkeypatch, pg_url, pg_session_factory, make_app, test_client_factory
):
    """GATE 11, closed rather than blunted (per-user keys slice 3, 2026-12-07).

    Migration 0076 put `created_by` INTO the active-name unique key, so moving
    a profile to someone can breach it: the recipient may already own an active
    profile with this name. The one-step transfer first returned 500 for that
    (a free, repeatable oracle on the victim's profile names), then a generic
    400, which still answered "does the victim own a profile named X?" at the
    price of the probe profile. Its own comment called that BLUNTED, NOT
    CLOSED: "the only true close is to not refuse".

    An offer does not refuse. The sender gets the same 200 whether or not the
    recipient owns an active profile with this name. The clash is told only to
    the recipient, at Accept, who already knows their own profile names; the
    offer stays open and the sender still sees "open".
    """
    for k, v in {
        "DATABASE_URL": pg_url,
        "SESSION_SECRET": "test-secret-at-least-16-chars",
        "ALLOWED_EMAIL_DOMAINS": "umu.se",
        "APP_BASE_URL": "http://testserver",
    }.items():
        monkeypatch.setenv(k, v)
    app = make_app()
    with pg_session_factory() as s:
        a = _user(s, "ta@umu.se")
        b = _user(s, "tb@umu.se")
        c = _user(s, "tc@umu.se")
        mine = _profile(s, a, name="Shared name")
        _profile(s, b, name="Shared name")  # b ALREADY owns this active name
        s.commit()
        pid, a_id, b_id = mine.id, a.id, b.id

    def client(uid):
        cl = test_client_factory(app)
        cl.cookies.set("session", app.state.session_signer.make(user_id=uid))
        return cl

    sender = client(a_id)
    to_c = sender.post(f"/api/profiles/{pid}/offer", json={"email": c.email})
    sender.delete(f"/api/profiles/{pid}/offer", params={"offer_id": to_c.json()["id"]})
    to_b = sender.post(f"/api/profiles/{pid}/offer", json={"email": b.email})
    assert (to_c.status_code, to_b.status_code) == (200, 200), (to_c.text, to_b.text)
    assert to_c.json().keys() == to_b.json().keys()
    assert to_b.json()["status"] == "open"

    from grant_lab.db.models import ProfileHandoverOffer

    with pg_session_factory() as s:
        offer_id = s.execute(
            select(ProfileHandoverOffer.id).where(ProfileHandoverOffer.status == "open")
        ).scalar_one()
    r = client(b_id).post(f"/api/profile-offers/{offer_id}/accept")
    assert r.status_code == 409, r.text
    assert r.json()["error"]["message"] == (
        "You already own a profile with this name. Rename yours, then accept."
    )

    # Nothing moved, the offer is still open, and the sender still sees "open".
    with pg_session_factory() as s:
        assert s.get(Profile, pid).created_by == a_id
    assert sender.get(f"/api/profiles/{pid}").json()["offer"]["status"] == "open"
```

Add `from sqlalchemy import select` to that file's imports. The test reads `c.email` and `b.email` after
the session closed; that works because the session factory does not expire on commit
(`expire_on_commit=False`, `db/session.py`). If it raises `DetachedInstanceError`, read the two emails
into locals inside the `with` block instead.

- [ ] **Step 3: Rewrite the three races in `tests/test_api_profile_transfer_concurrency.py`**

Change the module docstring's first line to `"""Two concurrent mutations on one profile row, now that a
handover is an offer the recipient accepts.` Add `from grant_lab.db.models import ProfileHandoverOffer`
to the imports (next to the existing `Profile, ProfileKind, User` import), and add this helper after
`_profile`:

```python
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
```

Replace `test_two_concurrent_transfers_do_not_both_authorize_against_the_old_owner` with:

```python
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
    alive, errors = _run_two([
        lambda: codes.__setitem__(
            "withdraw",
            owner_client.delete(
                f"/api/profiles/{pid}/offer", params={"offer_id": offer_id}
            ).status_code,
        ),
        lambda: codes.__setitem__(
            "accept", b_client.post(f"/api/profile-offers/{offer_id}/accept").status_code
        ),
    ])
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
```

Replace `test_a_transfer_and_a_viewer_add_do_not_error` with:

```python
def test_an_accept_and_a_viewer_add_do_not_error(
    make_app, monkeypatch, pg_url, pg_session_factory
):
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
    alive, errors = _run_two([
        lambda: codes.append(("accept", b_client.post(
            f"/api/profile-offers/{offer_id}/accept").status_code)),
        lambda: codes.append(("viewer", owner_client.post(
            f"/api/profiles/{pid}/viewers", json={"email": v_email}).status_code)),
    ])
    assert not any(alive), f"HUNG: threads still alive after {JOIN_TIMEOUT}s"
    assert not errors, f"a concurrent mutation raised: {errors}"
    assert all(code < 500 for _, code in codes), codes
```

Replace `test_an_edit_in_flight_holds_the_row_so_a_transfer_waits_for_it` with the same test, renamed
`test_an_edit_in_flight_holds_the_row_so_an_accept_waits_for_it`, changed in exactly these places:

1. Docstring: "An ordinary edit and an accept must commit in ONE order." and, in the last paragraph,
   "then start the accept. With the row lock the accept must WAIT …". Keep the F6 history paragraph.
2. Setup: after `p = _profile(s, owner)` add `o = _open_offer(s, p, owner, b)`, and change the unpack to
   `pid, oid, bid, offer_id = p.id, owner.id, b.id, o.id`.
3. Rename `transfer_done` to `accept_done` everywhere, and replace the `transfer()` function with:

```python
    def accept():
        c = _client_for(app, bid)
        results["accept"] = c.post(f"/api/profile-offers/{offer_id}/accept").status_code
        accept_done.set()
```

4. `tt = threading.Thread(target=accept, daemon=True)`.
5. Change the `finished_while_edit_paused` failure message to
   `"the accept committed while an authorized edit was still in flight; " f"the edit then wrote after
   its author lost access: {results}"`.
6. Final asserts: `assert results == {"edit": 200, "accept": 200}` and
   `assert (row.created_by, row.description) == (bid, "written while owner")`.
7. **Check WHICH statement waits, not only that one does** (outside review 2026-12-07). The old check
   counted any backend waiting on a lock. Without `FOR UPDATE` in `_open_offer_for_recipient`, the
   accept still waits behind the paused edit, but on its later `UPDATE profiles SET created_by`, after
   it has already decided on an unlocked read. The reviewer confirmed that wait in PostgreSQL, so the
   old check passes for Mutation C. Replace the line `transfer_waited_on_lock = False` and everything
   after it up to (not including) `finally:` with:

```python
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
```

   and replace `assert transfer_waited_on_lock` with:

```python
    assert waiting_query is not None, "the accept never waited on a lock"
    # The wait must be on the accept's locking READ of the profile row.
    # Without FOR UPDATE the accept still waits, but on its UPDATE of
    # created_by, after it has already authorized against an unlocked read.
    q = " ".join(waiting_query.split()).upper()
    assert q.startswith("SELECT") and "FOR UPDATE" in q, (
        f"the accept waited on its write, not on the locking read: {waiting_query!r}"
    )
```

   The paused edit sits idle inside its transaction (its `wait_event_type` is `Client`, not `Lock`),
   so the one backend waiting on a lock is the accept.

- [ ] **Step 4: Run the new and rewritten tests to see them fail**

```bash
cd $W && uv run pytest tests/test_api_profile_handover.py tests/test_api_profile_name_privacy.py tests/test_api_profile_transfer_concurrency.py -q 2>&1 | tail -3
```

Expected: the 12 new handover tests, gate 11 and the three races fail (no accept or decline route, no
`incoming_offers`).

- [ ] **Step 5: Add the incoming list**

In `src/grant_lab/web/api/profiles.py`, directly above `class ProfilesListOut`, add:

```python
class IncomingOfferOut(BaseModel):
    """An open handover offer addressed to the caller, for their Profiles page.

    The recipient usually cannot READ the profile yet (it is private until they
    accept). Its name and who sent it are the point of the offer, and are all
    this shows."""

    id: int
    profile_id: int
    profile_name: str
    from_name: str
    created_at: datetime
```

Change `ProfilesListOut` to:

```python
class ProfilesListOut(BaseModel):
    profiles: list[ProfileListItemOut]
    incoming_offers: list[IncomingOfferOut]
```

In `list_profiles`, inside the `with sf() as session:` block after `out = […]`, add:

```python
        incoming = [
            IncomingOfferOut(
                id=offer.id,
                profile_id=offer.profile_id,
                profile_name=profile_name,
                from_name=from_name or from_email,
                created_at=offer.created_at,
            )
            for offer, profile_name, from_name, from_email in session.execute(
                select(ProfileHandoverOffer, Profile.name, User.name, User.email)
                .join(Profile, Profile.id == ProfileHandoverOffer.profile_id)
                .join(User, User.id == ProfileHandoverOffer.from_user_id)
                .where(
                    ProfileHandoverOffer.to_user_id == user.id,
                    ProfileHandoverOffer.status == "open",
                    Profile.is_active.is_(True),
                )
                .order_by(ProfileHandoverOffer.id)
            ).all()
        ]
```

and change the return to `return ProfilesListOut(profiles=out, incoming_offers=incoming)`.

- [ ] **Step 6: Replace the one-step transfer with Accept and Decline**

In `src/grant_lab/web/api/profiles.py`:

1. Delete `class ProfileTransferIn`, `class ProfileTransferOut` and the whole `transfer_profile_owner`
   function (decorator, docstring, body).
2. At the end of the handover section added in Task 2 (after `withdraw_profile_offer`), add:

```python
class OfferAcceptOut(BaseModel):
    """`outgoing_lost_read` is the REALIZED outcome for the previous owner,
    computed after any keep-read-access row is written -- unlike the
    same-named field on `GET /api/profiles/{id}`, which is the hypothetical
    asked BEFORE the act (D17)."""

    profile_id: int
    owner: ProfileViewerOut
    outgoing_lost_read: bool


class OfferDeclineOut(BaseModel):
    id: int
    status: Literal["declined"]


_NAME_CLASH = "You already own a profile with this name. Rename yours, then accept."


def _open_offer_for_recipient(
    session, *, offer_id: int, user: User
) -> tuple[Profile, ProfileHandoverOffer]:
    """The open offer `user` may answer, with its PROFILE row locked.

    404 for an offer that does not exist or is not addressed to `user`: one
    answer for both, so offer ids are not an oracle. 409 for an offer that is
    no longer open, or whose profile was deleted.

    The first read only finds the profile id. Then the profile row is locked
    (the same lock _profile_for_edit takes, so an accept and a withdraw run one
    at a time), and only THEN is the offer read again for its status, with
    populate_existing: the first read put the row in this session's identity
    map, and without populate_existing the second read hands back the stale
    object and misses a withdraw that committed while this request waited.
    """
    first = session.get(ProfileHandoverOffer, offer_id)
    if first is None or first.to_user_id != user.id:
        raise HTTPException(status_code=404, detail="offer not found")
    p = session.execute(
        select(Profile).where(Profile.id == first.profile_id).with_for_update()
    ).scalar_one()
    offer = session.execute(
        select(ProfileHandoverOffer)
        .where(ProfileHandoverOffer.id == offer_id)
        .execution_options(populate_existing=True)
    ).scalar_one()
    if offer.status != "open" or p.is_active is False:
        raise HTTPException(status_code=409, detail="this offer is no longer open")
    return p, offer


@router.post("/profile-offers/{offer_id}/accept", response_model=OfferAcceptOut)
def accept_profile_offer(
    request: Request,
    offer_id: int,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """The recipient accepts: ownership moves, in ONE transaction.

    Ownership is load-bearing in SEVEN places -- `readable_profile_ids`'s owner
    arm (web/profile_access.py), `_profile_for_edit`, `get_profile`,
    `update_profile`, `replace_profile_viewers`, `add_profile_viewer`, and
    `get_call_detail`'s profile resolution (web/api/calls.py) -- which is why
    this is one transaction and not four endpoints.

    A name clash (the recipient already owns an active profile with this name,
    which uq_profiles_active_owner_name forbids) is told to the RECIPIENT, who
    knows their own profile names, and the offer stays open. The pre-check
    gives the message; the IntegrityError converter catches the race where the
    recipient creates a same-named profile meanwhile. It wraps the whole
    `with` block, not session.commit(): the breach surfaces at the next
    AUTOFLUSH, several statements before any commit.

    Not extracted into a helper: tests/architecture/
    test_profile_access_single_source.py exempts THIS function by name from the
    ProfileViewer ban, because it moves viewer rows.
    """
    sf = request.app.state.session_factory
    try:
        with sf() as session:
            p, offer = _open_offer_for_recipient(session, offer_id=offer_id, user=user)
            clash = session.scalar(
                select(Profile.id).where(
                    Profile.created_by == user.id,
                    Profile.name == p.name,
                    Profile.is_active.is_(True),
                )
            )
            if clash is not None:
                raise HTTPException(status_code=409, detail=_NAME_CLASH)

            target = session.get(User, user.id)
            # Never None: Profile.created_by is nullable=False with
            # ondelete="RESTRICT", so a referenced user row cannot be deleted.
            outgoing = session.get(User, p.created_by)

            # 1. The new owner may already hold a viewer row. Delete it so the
            # ProfileViewer invariant "the owner never has a row"
            # (db/models/profiles.py) stays true.
            session.execute(
                delete(ProfileViewer).where(
                    ProfileViewer.profile_id == p.id,
                    ProfileViewer.user_id == target.id,
                )
            )

            # 2. Move ownership.
            p.created_by = target.id

            # 3. Give the new owner a subscription, mirroring profiles/create.py.
            # NEVER touch the old owner's row: deleting it destroys their
            # digest_enabled choice beyond a re-share's ability to restore it,
            # and digest/assemble.py already filters the digest through
            # readable_profile_ids.
            already_subscribed = session.scalar(
                select(Subscription.user_id).where(
                    Subscription.user_id == target.id,
                    Subscription.profile_id == p.id,
                )
            )
            if already_subscribed is None:
                session.add(Subscription(user_id=target.id, profile_id=p.id, digest_enabled=True))

            # 4. Keep the old owner's read access if the offer asked for it.
            # Computed AFTER step 2. outgoing.id != target.id always holds:
            # ck_profile_handover_offers_not_to_self.
            if offer.keep_read_access:
                already_viewer = session.scalar(
                    select(ProfileViewer.user_id).where(
                        ProfileViewer.profile_id == p.id,
                        ProfileViewer.user_id == outgoing.id,
                    )
                )
                if already_viewer is None:
                    session.add(ProfileViewer(profile_id=p.id, user_id=outgoing.id))

            # A default_profile_id the old owner can no longer read must not
            # keep pointing their dashboard at a profile they cannot open.
            outgoing_lost_read = not can_read_profile(session, outgoing, p.id)
            if outgoing_lost_read and outgoing.default_profile_id == p.id:
                outgoing.default_profile_id = None

            offer.status, offer.resolved_at = "accepted", datetime.now(UTC)
            session.commit()
            owner_out = ProfileViewerOut(user_id=target.id, name=target.name, email=target.email)
            accepted_id = p.id
    except IntegrityError as e:
        raise HTTPException(status_code=409, detail=_NAME_CLASH) from e

    return OfferAcceptOut(
        profile_id=accepted_id, owner=owner_out, outgoing_lost_read=outgoing_lost_read
    )


@router.post("/profile-offers/{offer_id}/decline", response_model=OfferDeclineOut)
def decline_profile_offer(
    request: Request,
    offer_id: int,
    user: User = Depends(get_current_user),  # noqa: B008
):
    """The recipient says no. Nothing about the profile changes; the sender
    sees "declined" and nothing more."""
    sf = request.app.state.session_factory
    with sf() as session:
        _p, offer = _open_offer_for_recipient(session, offer_id=offer_id, user=user)
        offer.status, offer.resolved_at = "declined", datetime.now(UTC)
        session.commit()
    return OfferDeclineOut(id=offer_id, status="declined")
```

3. In `_profile_for_edit`'s comment block, delete the line
   `#   PUT  /profiles/{id}/owner       transfer_profile_owner`. Then recount the numbers that comment
   states ("NINE call sites, reaching EIGHTEEN routes", "SIX of those are reads"):

```bash
cd $W && grep -n "_profile_for_edit(session" src/grant_lab/web/api/*.py
```

   Write the measured counts into the comment (call sites = lines found; routes = the profile routes
   listed plus the board routes `boards.py::_board_for_edit` reaches). Do not copy a number from this
   plan.
4. In `update_profile`'s comment "authorize and write under the same row lock a transfer takes", change
   "a transfer takes" to "an accept takes". In `ProfileDetailOut`, change the comment on
   `outgoing_lost_read` from "not only on the PUT /owner response" to "not only on the accept response".
   Then run `grep -n -i "transfer\|/owner" src/grant_lab/web/api/profiles.py` and read every hit. Keep
   `transfer_read_effect` (its name and its callers) and history comments that describe a past event
   (for example the F6 review note). Reword any comment that still describes `PUT /owner` or
   `transfer_profile_owner` as current, so it names `accept_profile_offer` instead.

- [ ] **Step 7: Delete the old transfer tests**

```bash
cd $W && git rm -q tests/test_api_profile_transfer.py
```

Every case it held is now in `tests/test_api_profile_handover.py`, except the self-transfer case, which
became a refusal (`test_unknown_inactive_and_current_owner_recipients_get_the_SAME_400`).

- [ ] **Step 8: Update the profile-access gate**

In `tests/architecture/test_profile_access_single_source.py`:

1. In `DELEGATION_PINS`, delete the comment that starts `# Task 3: transfer moves ProfileViewer rows`
   and the `"web/api/profiles.py::transfer_profile_owner": "_profile_for_edit",` entry under it.
2. In `EXPECTED_DELEGATION_PINS`, delete `"web/api/profiles.py::transfer_profile_owner",`.
3. In `EXEMPT_PROFILE_FUNCTIONS`, replace the `"transfer_profile_owner": (…)` entry with:

```python
    "accept_profile_offer": (
        "moves ownership and the viewer rows that follow it; authorized by the open "
        "offer addressed to the caller, and asks can_read_profile for the read consequence"
    ),
```

4. In `test_pin_set_has_not_shrunk`'s docstring, the paragraph that starts "THE COUNTS ARE" says 12
   predicate pins and 9 delegation pins, and names `transfer_profile_owner` as the ninth. The real
   delegation set held 11 before this branch (slice 2 added the two funder routes without updating the
   prose). Rewrite that paragraph's delegation part to: the set now holds `set_default`, the four viewer
   and visibility operations, the two funder routes, the three decision routes, and the two offer routes
   (`offer_profile`, `withdraw_profile_offer`), which replaced `transfer_profile_owner` on 2026-12-07;
   `accept_profile_offer` is exempt from the negative half, not pinned. Count the set in the file and
   write the measured number; keep the paragraph's point that the assertions are on the SETS.

- [ ] **Step 9: Update the route baseline**

Run the Task 2 Step 6 command again. Expected diff: `-/api/profiles/{profile_id}/owner`,
`+/api/profile-offers/{offer_id}/accept`, `+/api/profile-offers/{offer_id}/decline`. Change
`_BASELINE_SIZE = 55` to `_BASELINE_SIZE = 56` and add:

```python
# 2026-12-07, per-user keys slice 3, Task 3: 55 -> 56 (-/api/profiles/{profile_id}/owner,
# +/api/profile-offers/{offer_id}/accept, +…/decline).
```

- [ ] **Step 10: Run the tests**

```bash
cd $W && uv run pytest tests/test_api_profile_handover.py tests/test_api_profile_name_privacy.py tests/test_api_profile_transfer_concurrency.py tests/architecture tests/test_api_profile_detail.py tests/test_api_profiles_create.py -q 2>&1 | tail -3
cd $W && grep -rn "profiles/{profile_id}/owner\|/owner\"\|transfer_profile_owner\|ProfileTransferIn\|ProfileTransferOut" src tests --include=*.py
```

Expected: all pass; the grep prints nothing.

- [ ] **Step 11: Mutation checks**

```bash
cd $W && cp src/grant_lab/web/api/profiles.py /tmp/s3-profiles.bak
```

Mutation C, an accept that does not take the profile lock: in `_open_offer_for_recipient`, delete
`.with_for_update()`.

```bash
cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_api_profile_transfer_concurrency.py -q -p no:cacheprovider -k "edit_in_flight" > /tmp/s3-m4.log 2>&1; echo "exit=$?"; tail -3 /tmp/s3-m4.log
cd $W && cp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && cmp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && echo RESTORED
```

Expected: `exit=1` ("the accept waited on its write, not on the locking read"), then `RESTORED`.
Before the 2026-12-07 review this mutant PASSED: the old check accepted any lock wait.

Mutation D, a closed offer accepted anyway: in `_open_offer_for_recipient`, change
`if offer.status != "open" or p.is_active is False:` to `if p.is_active is False:`.

```bash
cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_api_profile_handover.py -q -p no:cacheprovider -k "closed_offer" > /tmp/s3-m5.log 2>&1; echo "exit=$?"; tail -3 /tmp/s3-m5.log
cd $W && cp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && cmp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && echo RESTORED
```

Expected: `exit=1`, then `RESTORED`.

Mutation E, the name clash told to nobody: in `accept_profile_offer`, change
`if clash is not None:` to `if False:`.

```bash
cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_api_profile_name_privacy.py -q -p no:cacheprovider -k "name_collision" > /tmp/s3-m6.log 2>&1; echo "exit=$?"; tail -3 /tmp/s3-m6.log
cd $W && cp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && cmp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && echo RESTORED
```

Expected: `exit=0` — the IntegrityError converter still answers 409 with the same message. That is the
backstop doing its job, not a hollow test. Then run the inverse: keep `if False:` AND change the
`except IntegrityError` block to `except IntegrityError:` followed by `raise`. Expected `exit=1` (a
500). Restore with `cp` and `cmp` as above. Record both results.

- [ ] **Step 12: Regenerate, lint, commit**

The `git rm` in Step 7 already staged the deleted file. Do not name it to `git add`: Git answers
`fatal: pathspec … did not match any files` and exits 128.

```bash
cd $W && uv run python scripts/gen_architecture.py && git diff --stat docs/ARCHITECTURE.md
cd $W && uv run ruff format src/grant_lab/web/api/profiles.py tests/test_api_profile_handover.py tests/test_api_profile_name_privacy.py tests/test_api_profile_transfer_concurrency.py tests/architecture/test_profile_access_single_source.py tests/architecture/test_route_surface.py && uv run ruff check src tests && uv run mypy
cd $W && git add -A src/grant_lab/web/api/profiles.py tests/test_api_profile_handover.py tests/test_api_profile_name_privacy.py tests/test_api_profile_transfer_concurrency.py tests/architecture/test_profile_access_single_source.py tests/architecture/test_route_surface.py tests/architecture/app_routes.txt docs/ARCHITECTURE.md && git commit -m "feat(handover): the recipient accepts or declines an offer; the one-step PUT /owner transfer is removed

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

Backend delta for this task: **−6** (+12 new handover tests, −16 deleted with
`test_api_profile_transfer.py`, −2 gate cases for the removed pin; gate 11 and the three races are
rewritten one-for-one). The 16 is measured, not read off the file:
`uv run pytest --collect-only -q tests/test_api_profile_transfer.py` printed `16 tests collected` at
`3aadabd1`.

---

### Task 3b: A profile can be renamed, so a recipient can clear a name clash

Outside review 2026-12-07: Accept tells a recipient with a name clash to "Rename yours, then accept", but
`PUT /api/profiles/{id}` has no name field, so nothing could rename a profile. This task adds the backend
half; Task 6 adds the box on the Edit page.

**Files:**
- Modify: `src/grant_lab/web/api/profiles.py` (`ProfileUpdateIn`, `update_profile`)
- Modify: `tests/test_api_profile_handover.py` (append)
- Modify: `docs/ARCHITECTURE.md` (regenerated, if it changes)

**Interfaces:**
- Consumes: Task 3's accept route.
- Produces: `ProfileUpdateIn.name: str | None = None`. `None`, or the key left out, keeps the name, so
  every existing caller and test means what it meant. The name is stripped. Empty or over 200 characters
  is a 400 `"name must be 1 to 200 characters"`. A name the profile's OWNER already uses on another active
  profile is a 409 `"profile name already exists"` (the same words as create).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_api_profile_handover.py`:

```python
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
    assert r.json()["error"]["message"] == "profile name already exists"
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
        assert r.json()["error"]["message"] == "name must be 1 to 200 characters"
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
    assert refused.json()["error"]["message"] == (
        "You already own a profile with this name. Rename yours, then accept."
    )

    assert _rename(client_for(bob), bobs_own, "Shared name (mine)").status_code == 200
    r = client_for(bob).post(ACCEPT.format(offer_id))
    assert r.status_code == 200, r.text
    with sf() as s:
        assert s.get(Profile, offered).created_by == bob
        assert s.get(ProfileHandoverOffer, offer_id).status == "accepted"
    assert _name(sf, bobs_own) == "Shared name (mine)"
```

A rename changes the rank fingerprint, so these PUTs schedule `post_edit.refresh_and_backfill_in_background`
with `refresh_embedding=False` (the name is not in the embedding text). That only queues ranking jobs in
the database; it makes no Ollama or Anthropic call.

- [ ] **Step 2: Run them to see them fail**

```bash
cd $W && uv run pytest tests/test_api_profile_handover.py -q -k "rename or missing_name or too_long" 2>&1 | tail -3
```

Expected: 4 failed (the route ignores `name` today: nothing is renamed, nothing is refused).

- [ ] **Step 3: Add the name to the edit route**

In `src/grant_lab/web/api/profiles.py`:

1. In `class ProfileUpdateIn(StructuredFieldsIn):`, add as the first field:

```python
    # Optional, so every existing caller keeps its meaning: None (or the key
    # left out) keeps the name. Added so a recipient told "Rename yours, then
    # accept" has a way to rename (outside review 2026-12-07).
    name: str | None = None
```

2. In `update_profile`, directly after the `unknown currency` refusal, add:

```python
    new_name = None if body.name is None else body.name.strip()
    if new_name is not None and not 1 <= len(new_name) <= 200:
        raise HTTPException(status_code=400, detail="name must be 1 to 200 characters")
```

3. Directly after `p.description = body.description`, add:

```python
        if new_name is not None:
            p.name = new_name
```

   It must stay between `old_rank_fp = rank_fingerprint(p)` and `new_rank_fp = rank_fingerprint(p)`: the
   name is a rank input, so a rename schedules re-rating like any other ranked-field edit.

4. Replace the `session.commit()` at the end of the `with sf() as session:` block (the one directly above
   the comment `# Schedule on the RANK fingerprint, not on \`body.description\`.`) with:

```python
        try:
            session.commit()
        except IntegrityError as e:
            # uq_profiles_active_owner_name: the OWNER already has another
            # active profile with this name. The same words as create's 409.
            raise HTTPException(status_code=409, detail="profile name already exists") from e
```

- [ ] **Step 4: Run the tests**

```bash
cd $W && uv run pytest tests/test_api_profile_handover.py tests/test_api_profile_detail.py tests/test_api_profile_transfer_concurrency.py tests/architecture -q 2>&1 | tail -3
```

Expected: all pass.

- [ ] **Step 5: Mutation check — a clash must be a 409, not a crash**

```bash
cd $W && cp src/grant_lab/web/api/profiles.py /tmp/s3-profiles.bak
```

In `update_profile`, put back the bare `session.commit()` (delete the `try:`, the `except IntegrityError`
line and its `raise`, and dedent `session.commit()`).

```bash
cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_api_profile_handover.py -q -p no:cacheprovider -k "another_active_name" > /tmp/s3-m6b.log 2>&1; echo "exit=$?"; tail -3 /tmp/s3-m6b.log
cd $W && cp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && cmp /tmp/s3-profiles.bak src/grant_lab/web/api/profiles.py && echo RESTORED
```

Expected: `exit=1` (the IntegrityError escapes as a 500), then `RESTORED`.

- [ ] **Step 6: Regenerate, lint, commit**

```bash
cd $W && uv run python scripts/gen_architecture.py && git diff --stat docs/ARCHITECTURE.md
cd $W && uv run ruff format src/grant_lab/web/api/profiles.py tests/test_api_profile_handover.py && uv run ruff check src tests && uv run mypy
cd $W && git add src/grant_lab/web/api/profiles.py tests/test_api_profile_handover.py docs/ARCHITECTURE.md && git commit -m "feat(profiles): a profile can be renamed, so a recipient can clear a name clash and accept

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

Backend delta for this task: **+4**.

---

### Task 4: Create a profile by hand

**Files:**
- Modify: `src/grant_lab/profiles/create.py`
- Modify: `src/grant_lab/web/api/profiles.py` (`ProfileCreateIn`, `create_profile`)
- Create: `tests/test_profiles_create_by_hand.py`

**Interfaces:**
- Produces:
  - `create_profile_by_hand(*, session, owner_id: int, name: str, kind: str, level: str | None, structured: dict, description: str) -> Profile`
    in `grant_lab.profiles.create`. The caller commits.
  - `ProfileCreateIn.fill: Literal["draft", "by_hand"] = "draft"`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_profiles_create_by_hand.py`:

```python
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
    edit = client.put(f"/api/profiles/{pid}", json={"description": "Edited at once.", "level": "group"})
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
```

- [ ] **Step 2: Run them to see them fail**

```bash
cd $W && uv run pytest tests/test_profiles_create_by_hand.py -q 2>&1 | tail -3
```

Expected: collection error, `ImportError: cannot import name 'create_profile_by_hand'`.

- [ ] **Step 3: Add the service**

Replace `create_profile_with_bootstrap` in `src/grant_lab/profiles/create.py` with these three functions
(the `Profile(...)` constructor and its long `visibility="private"` comment move into
`_insert_profile` unchanged):

```python
def _insert_profile(
    *,
    session,
    owner_id: int,
    name: str,
    kind: str,
    level: str | None,
    structured: dict,
    description: str,
) -> Profile:
    """Insert the profile, subscribe its creator, and make it their default
    profile if they have none. The CALLER commits."""
    p = Profile(
        name=name,
        kind=kind,
        level=level,
        description=description,
        structured=structured,
        created_by=owner_id,
        # PRIVATE, explicitly — "profiles are personal" (decision 2026-09-04;
        # review 2026-10-06 M11, still open on 2026-10-26). The COLUMN's server
        # default is 'org' and must stay that way: migration 0070 had to leave
        # every pre-existing row readable, and nobody's Monday digest was allowed
        # to change. But that default also governed every NEW profile, so a
        # colleague's research direction became org-readable the moment it was
        # created. Sharing is unchanged and still explicit —
        # PUT /profiles/{id}/visibility widens one to 'org', and profile_viewers
        # rows share it with named people; it is simply no longer the default.
        visibility="private",
    )
    session.add(p)
    session.flush()  # populate p.id
    session.add(Subscription(user_id=owner_id, profile_id=p.id, digest_enabled=True))
    u = session.get(User, owner_id)
    if u is not None and u.default_profile_id is None:
        u.default_profile_id = p.id
    return p


def create_profile_with_bootstrap(
    *,
    session,
    owner_id: int,
    name: str,
    kind: str,
    level: str | None,
    structured: dict,
    seed_payload: dict,
) -> Profile:
    """Atomic: insert the profile (empty description), enqueue its bootstrap
    job, subscribe the creator, and seed their default profile if unset.
    The CALLER commits, so any failure rolls all of it back (no orphan
    profile). The edit form stays locked while the job is queued or running."""
    p = _insert_profile(
        session=session,
        owner_id=owner_id,
        name=name,
        kind=kind,
        level=level,
        structured=structured,
        description="",
    )
    session.add(ProfileBootstrapJob(profile_id=p.id, status="queued", seed=seed_payload))
    return p


def create_profile_by_hand(
    *,
    session,
    owner_id: int,
    name: str,
    kind: str,
    level: str | None,
    structured: dict,
    description: str,
) -> Profile:
    """A profile the user fills in themselves: NO bootstrap job, so the edit
    form is open at once and no model is asked to draft anything. This is the
    path for a user with no Anthropic key (per-user keys spec, Part 3 "No key
    yet"). The CALLER commits."""
    return _insert_profile(
        session=session,
        owner_id=owner_id,
        name=name,
        kind=kind,
        level=level,
        structured=structured,
        description=description,
    )
```

- [ ] **Step 4: Add `fill` to the create route**

In `src/grant_lab/web/api/profiles.py`:

1. Change the import to `from grant_lab.profiles.create import create_profile_by_hand,
   create_profile_with_bootstrap`.
2. In `class ProfileCreateIn`, after `mission_text: str = ""`, add:

```python
    # "draft": a bootstrap job drafts the description from publications and
    # text, and the edit form is locked until it finishes. "by_hand": no job;
    # `mission_text` becomes the description and the form is open at once.
    fill: Literal["draft", "by_hand"] = "draft"
```

3. Give `create_profile` a `background: BackgroundTasks` parameter, after `body: ProfileCreateIn`.
4. After the `mission_text` size check, add:

```python
    if body.fill == "by_hand" and (
        body.orcids.strip() or body.names_affiliations.strip() or body.pasted_grants.strip()
    ):
        raise HTTPException(
            status_code=400, detail="publications and past grants are only used when drafting"
        )
```

5. Replace the `try: with sf() as session: profile = create_profile_with_bootstrap(…) …` block with:

```python
    try:
        with sf() as session:
            if body.fill == "by_hand":
                profile = create_profile_by_hand(
                    session=session,
                    owner_id=user.id,
                    name=body.name,
                    kind=kind,
                    level=level_val,
                    structured={**user_structured},
                    description=body.mission_text.strip(),
                )
            else:
                profile = create_profile_with_bootstrap(
                    session=session,
                    owner_id=user.id,
                    name=body.name,
                    kind=kind,
                    level=level_val,
                    structured={**user_structured},
                    seed_payload=seed_payload,
                )
            session.commit()
            session.refresh(profile)
            new_id = profile.id
            has_description = bool((profile.description or "").strip())
    except IntegrityError as e:
        raise HTTPException(status_code=409, detail="profile name already exists") from e
    # A drafted profile starts matching when its bootstrap job finishes
    # (profiles/bootstrap_worker.py). A by-hand profile with a description
    # starts now; one without starts on its first save in the edit form.
    if body.fill == "by_hand" and has_description:
        background.add_task(
            post_edit.refresh_and_backfill_in_background,
            session_factory=sf,
            embed_client=request.app.state.embed_client,
            profile_id=new_id,
            refresh_embedding=True,
        )
    return ProfileCreateOut(id=new_id)
```

- [ ] **Step 5: Run the tests**

```bash
cd $W && uv run pytest tests/test_profiles_create_by_hand.py tests/test_profiles_create_service.py tests/test_api_profiles_create.py tests/test_api_profile_name_privacy.py -q 2>&1 | tail -3
```

Expected: all pass (5 new).

- [ ] **Step 6: Mutation check — by hand must not queue a draft**

```bash
cd $W && cp src/grant_lab/profiles/create.py /tmp/s3-create.bak
```

In `create_profile_by_hand`, replace the body with
`p = _insert_profile(session=session, owner_id=owner_id, name=name, kind=kind, level=level, structured=structured, description=description)`,
then `session.add(ProfileBootstrapJob(profile_id=p.id, status="queued", seed={}))`, then `return p`.

```bash
cd $W && PYTHONDONTWRITEBYTECODE=1 uv run pytest tests/test_profiles_create_by_hand.py -q -p no:cacheprovider > /tmp/s3-m7.log 2>&1; echo "exit=$?"; tail -3 /tmp/s3-m7.log
cd $W && cp /tmp/s3-create.bak src/grant_lab/profiles/create.py && cmp /tmp/s3-create.bak src/grant_lab/profiles/create.py && echo RESTORED
```

Expected: `exit=1` (`test_a_keyless_user_creates_by_hand_and_can_edit_at_once` fails on the job count
and on the edit's 409 "still drafting"), then `RESTORED`.

- [ ] **Step 7: Regenerate, lint, commit**

```bash
cd $W && uv run python scripts/gen_architecture.py && git diff --stat docs/ARCHITECTURE.md
cd $W && uv run ruff format src/grant_lab/profiles/create.py src/grant_lab/web/api/profiles.py tests/test_profiles_create_by_hand.py && uv run ruff check src tests && uv run mypy
cd $W && git add src/grant_lab/profiles/create.py src/grant_lab/web/api/profiles.py tests/test_profiles_create_by_hand.py docs/ARCHITECTURE.md && git commit -m "feat(profiles): create a profile by hand, with no drafting job and no key needed

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

Backend delta for this task: **+5**.

---

### Task 5: The Ownership card sends offers; the Profiles page answers them

**Files:**
- Modify: `frontend/src/api/schema.gen.ts` (regenerated, never hand-edited)
- Modify: `frontend/src/api/profiles.ts`
- Modify: `frontend/src/api/profiles.test.tsx`
- Create: `frontend/src/routes/ProfileHandoverCard.tsx`, `frontend/src/routes/ProfileHandoverCard.test.tsx`
- Delete: `frontend/src/routes/ProfileTransferCard.tsx`, `frontend/src/routes/ProfileTransferCard.test.tsx`
- Create: `frontend/src/routes/IncomingOfferCard.tsx`, `frontend/src/routes/IncomingOfferCard.test.tsx`
- Modify: `frontend/src/routes/ProfileDetail.tsx`, `frontend/src/routes/ProfileDetail.test.tsx`,
  `frontend/src/routes/ProfilesList.tsx`, `frontend/src/routes/ProfilesList.test.tsx`
- Modify: `frontend/src/routes/BoardsList.test.tsx` (one comment)

**Interfaces:**
- Consumes: the routes and schemas from Tasks 2–4.
- Produces: hooks `useOfferProfile(id)`, `useWithdrawProfileOffer(id)`, `useAcceptProfileOffer()`,
  `useDeclineProfileOffer()`; types `ProfileOffer`, `IncomingOffer`, `ProfileOfferBody`; components
  `ProfileHandoverCard({profileId, outgoingLostRead, offer})` and
  `IncomingOfferCard({offer, busy, acceptError, declineFailed, onAccept, onDecline})`. The incoming card
  only shows and reports clicks; `ProfilesList` owns Accept, Decline and the navigation after Accept.
  `useWithdrawProfileOffer(id).mutate(offerId)` takes the id of the offer the card shows.

- [ ] **Step 1: Regenerate the API types**

```bash
cd $W && . "$HOME/.nvm/nvm.sh" && nvm use 22 >/dev/null && EMBEDDING_MODEL=bge-m3 bash scripts/gen_openapi_types.sh && git diff --stat frontend/src/api/schema.gen.ts
```

Expected: `schema.gen.ts` gains `/api/profiles/{profile_id}/offer` (post, delete),
`/api/profile-offers/{offer_id}/accept`, `…/decline`, the schemas `ProfileOfferIn`, `ProfileOfferOut`,
`IncomingOfferOut`, `OfferAcceptOut`, `OfferDeclineOut`, the fields `ProfileOfferOut.id`,
`ProfileDetailOut.offer`, `ProfilesListOut.incoming_offers`, `ProfileCreateIn.fill` and
`ProfileUpdateIn.name`, the required `offer_id` query parameter on the DELETE, and loses `/api/profiles/{profile_id}/owner`,
`ProfileTransferIn` and `ProfileTransferOut`.

- [ ] **Step 2: Replace the transfer hook with the offer hooks**

In `frontend/src/api/profiles.ts`, delete the `// --- ownership transfer ---` section (the
`ProfileTransferBody` type and `useTransferProfileOwner`), and put this in its place:

```ts
// --- handing a profile over: an offer the recipient accepts ---------------
//
// The owner (or an admin) offers and withdraws; NOTHING about the profile
// changes until the recipient accepts. The recipient answers from their
// Profiles page, where `GET /api/profiles` lists `incoming_offers`.

export type ProfileOffer = components["schemas"]["ProfileOfferOut"];
export type IncomingOffer = components["schemas"]["IncomingOfferOut"];
export type ProfileOfferBody = components["schemas"]["ProfileOfferIn"];

/** POST /api/profiles/{id}/offer. The profile detail carries the offer, so it
 *  is the one cache that goes stale: nothing else changed. */
export function useOfferProfile(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: ProfileOfferBody) =>
      unwrap(
        await api.POST("/api/profiles/{profile_id}/offer", {
          params: { path: { profile_id: id } },
          body,
        }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["profile", id] }),
  });
}

/** DELETE /api/profiles/{id}/offer?offer_id=…. Takes the id of the offer the
 *  card SHOWS, so a stale tab cannot take back a newer offer. */
export function useWithdrawProfileOffer(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (offerId: number) =>
      unwrap(
        await api.DELETE("/api/profiles/{profile_id}/offer", {
          params: { path: { profile_id: id }, query: { offer_id: offerId } },
        }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["profile", id] }),
  });
}

/** POST /api/profile-offers/{offer_id}/accept. Ownership moves, so every
 *  cache that names the caller's profiles goes stale: the list (and its
 *  incoming offers), the profile itself, the dashboard's Profile facet
 *  (built from ["calls"]) and the digest's subscription list.
 *
 *  Navigate after an accept from the PAGE that calls this (ProfilesList),
 *  never from a per-call onSuccess inside the offer's card: the awaited
 *  refetch below removes that card, and TanStack Query skips a per-call
 *  onSuccess once its component has unmounted (outside review 2026-12-07). */
export function useAcceptProfileOffer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (offerId: number) =>
      unwrap(
        await api.POST("/api/profile-offers/{offer_id}/accept", {
          params: { path: { offer_id: offerId } },
        }),
      ),
    onSuccess: (out) =>
      Promise.all([
        qc.invalidateQueries({ queryKey: ["profiles"] }),
        qc.invalidateQueries({ queryKey: ["profile", out.profile_id] }),
        qc.invalidateQueries({ queryKey: ["calls"] }),
        qc.invalidateQueries({ queryKey: ["me-settings"] }),
      ]),
  });
}

/** POST /api/profile-offers/{offer_id}/decline. Only the list changes. */
export function useDeclineProfileOffer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (offerId: number) =>
      unwrap(
        await api.POST("/api/profile-offers/{offer_id}/decline", {
          params: { path: { offer_id: offerId } },
        }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["profiles"] }),
  });
}
```

- [ ] **Step 3: Replace the two transfer hook tests**

In `frontend/src/api/profiles.test.tsx`, in the import list replace `useTransferProfileOwner,` with
`useAcceptProfileOffer,` (keep the list alphabetical: put it first) and add `useOfferProfile,` after
`useCreateProfile,`. Inside the `describe("a profile write marks every cache the next screen reads stale"`
block, replace the two tests `"a transfer that loses read leaves the profiles LIST stale"` and
`"a transfer leaves the dashboard's profile facet stale"` with:

```tsx
  it("accepting an offer leaves the profiles list and the dashboard facet stale", async () => {
    // The accepted profile joins the caller's list and the rail's profile
    // picker, and the offer leaves `incoming_offers`.
    vi.spyOn(clientMod.api, "POST").mockResolvedValue({
      data: { profile_id: 3, outgoing_lost_read: false, owner: { user_id: 8, name: "G", email: "g@umu.se" } },
      error: undefined,
    } as never);
    const qc = new QueryClient();
    qc.setQueryData(["profiles"], { profiles: [], incoming_offers: [{ id: 11 }] });
    qc.setQueryData(CALLS_KEY, { facets: { profiles: [] } });
    expect(stale(qc, ["profiles"])).toBe(false);
    const { result } = renderHook(() => useAcceptProfileOffer(), { wrapper: wrapper(qc) });
    await result.current.mutateAsync(11);
    expect(stale(qc, ["profiles"])).toBe(true);
    expect(stale(qc, CALLS_KEY)).toBe(true);
  });

  it("an offer leaves the profile detail stale, so the Ownership card shows it", async () => {
    vi.spyOn(clientMod.api, "POST").mockResolvedValue({
      data: { id: 21, status: "open", to_email: "g@umu.se", created_at: "2026-12-07T10:00:00Z" },
      error: undefined,
    } as never);
    const qc = new QueryClient();
    qc.setQueryData(["profile", 3], { id: 3, offer: null });
    expect(stale(qc, ["profile", 3])).toBe(false);
    const { result } = renderHook(() => useOfferProfile(3), { wrapper: wrapper(qc) });
    await result.current.mutateAsync({ email: "g@umu.se", keep_read_access: false });
    expect(stale(qc, ["profile", 3])).toBe(true);
  });
```

- [ ] **Step 4: Write the card tests**

```bash
cd $W && git rm -q frontend/src/routes/ProfileTransferCard.tsx frontend/src/routes/ProfileTransferCard.test.tsx
```

Create `frontend/src/routes/ProfileHandoverCard.test.tsx`:

```tsx
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import * as clientMod from "../api/client";
import type { ProfileOffer } from "../api/profiles";
import { renderWithProviders } from "../test-utils";
import { ProfileHandoverCard } from "./ProfileHandoverCard";

afterEach(() => {
  vi.restoreAllMocks();
});

const OFFER_PATH = "/api/profiles/{profile_id}/offer";
const PARAMS = { params: { path: { profile_id: 5 } } };
const OPEN: ProfileOffer = {
  id: 21,
  status: "open",
  to_email: "bob@umu.se",
  created_at: "2026-12-07T10:00:00Z",
};

function renderCard({
  outgoingLostRead = false,
  offer = null,
}: { outgoingLostRead?: boolean; offer?: ProfileOffer | null } = {}) {
  return renderWithProviders(
    <ProfileHandoverCard profileId={5} outgoingLostRead={outgoingLostRead} offer={offer} />,
  );
}

it("warns an owner who would lose access once the offer is accepted", () => {
  renderCard({ outgoingLostRead: true });
  expect(screen.getByRole("alert")).toHaveTextContent(/lose access/i);
});

// The field already answers "would THIS caller lose anything" (false for an
// admin owner and for an admin who is not the owner), so the card renders it
// as given and never re-derives "is owner" from can_edit.
it("does not warn when the field says nothing would be lost", () => {
  renderCard({ outgoingLostRead: false });
  expect(screen.queryByRole("alert")).toBeNull();
});

it("sends an offer, and says the profile stays yours until it is accepted", async () => {
  const post = vi.spyOn(clientMod.api, "POST").mockResolvedValue({ data: OPEN, error: undefined } as never);
  renderCard();
  expect(screen.getByText(/stays yours until they accept/i)).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText(/email/i), "bob@umu.se");
  await userEvent.click(screen.getByLabelText(/keep the current owner's read access/i));
  await userEvent.click(screen.getByRole("button", { name: /send offer/i }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(OFFER_PATH, {
      ...PARAMS,
      body: { email: "bob@umu.se", keep_read_access: true },
    }),
  );
});

it("shows an open offer instead of the form, and withdraws it", async () => {
  const del = vi
    .spyOn(clientMod.api, "DELETE")
    .mockResolvedValue({ data: { ...OPEN, status: "withdrawn" }, error: undefined } as never);
  renderCard({ offer: OPEN });
  expect(screen.getByText(/offered to bob@umu\.se/i)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /send offer/i })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: /withdraw offer/i }));
  // The DELETE names the offer shown, not just the profile.
  await waitFor(() =>
    expect(del).toHaveBeenCalledWith(OFFER_PATH, {
      params: { path: { profile_id: 5 }, query: { offer_id: 21 } },
    }),
  );
});

it("tells the sender the last offer was declined, and offers the form again", () => {
  renderCard({ offer: { ...OPEN, status: "declined" } });
  expect(screen.getByText(/bob@umu\.se declined your offer/i)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /send offer/i })).toBeInTheDocument();
});

it("names an already-open offer, and stays generic for every other refusal", async () => {
  const post = vi.spyOn(clientMod.api, "POST");
  post.mockResolvedValueOnce({
    data: undefined,
    error: { error: { code: "conflict", message: "this profile already has an open offer" } },
    response: { status: 409, ok: false },
  } as never);
  renderCard();
  await userEvent.type(screen.getByLabelText(/email/i), "bob@umu.se");
  await userEvent.click(screen.getByRole("button", { name: /send offer/i }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/already has an open offer/i);

  post.mockResolvedValueOnce({
    data: undefined,
    error: { error: { code: "bad_request", message: "could not offer profile" } },
    response: { status: 400, ok: false },
  } as never);
  await userEvent.click(screen.getByRole("button", { name: /send offer/i }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/check the email address/i));
});
```

Create `frontend/src/routes/IncomingOfferCard.test.tsx`. The card only shows an offer and reports
clicks; ProfilesList owns the two mutations and the navigation (Step 6 says why):

```tsx
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import type { IncomingOffer } from "../api/profiles";
import { renderWithProviders } from "../test-utils";
import { IncomingOfferCard } from "./IncomingOfferCard";

afterEach(() => {
  vi.restoreAllMocks();
});

const OFFER: IncomingOffer = {
  id: 11,
  profile_id: 5,
  profile_name: "Pathology AI",
  from_name: "Ana",
  created_at: "2026-12-07T10:00:00Z",
};

function renderOffer(props: { busy?: boolean; acceptError?: string | null } = {}) {
  const onAccept = vi.fn();
  const onDecline = vi.fn();
  renderWithProviders(
    <IncomingOfferCard
      offer={OFFER}
      busy={props.busy ?? false}
      acceptError={props.acceptError ?? null}
      declineFailed={false}
      onAccept={onAccept}
      onDecline={onDecline}
    />,
  );
  return { onAccept, onDecline };
}

it("names the sender and the profile, and reports each click", async () => {
  const { onAccept, onDecline } = renderOffer();
  expect(screen.getByText(/Ana wants to hand you the profile “Pathology AI”/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Accept" }));
  await userEvent.click(screen.getByRole("button", { name: "Decline" }));
  expect(onAccept).toHaveBeenCalledTimes(1);
  expect(onDecline).toHaveBeenCalledTimes(1);
});

it("shows the refusal it is given, and disables both buttons while busy", () => {
  renderOffer({
    busy: true,
    acceptError: "You already own a profile with this name. Rename yours, then accept.",
  });
  expect(screen.getByRole("alert")).toHaveTextContent(/rename yours, then accept/i);
  expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Decline" })).toBeDisabled();
});
```

In `frontend/src/routes/ProfilesList.test.tsx`, change the first import line to
`import { screen, waitFor } from "@testing-library/react";`, and add below it:

```tsx
import userEvent from "@testing-library/user-event";
import { Route, Routes, useLocation } from "react-router-dom";
```

Then add at the end of the file:

```tsx
const INCOMING = {
  id: 11,
  profile_id: 5,
  profile_name: "Pathology AI",
  from_name: "Ana",
  created_at: "2026-12-07T10:00:00Z",
};

function LocationProbe() {
  return <span data-testid="loc">{useLocation().pathname}</span>;
}

function renderListWithRoutes() {
  return renderWithProviders(
    <>
      <Routes>
        <Route path="/profiles" element={<ProfilesList />} />
        <Route path="/profiles/:id" element={<span>profile page</span>} />
      </Routes>
      <LocationProbe />
    </>,
    { route: "/profiles" },
  );
}

it("shows offers for you above the list, even with no profiles yet", async () => {
  vi.spyOn(clientMod.api, "GET").mockResolvedValue({
    data: { profiles: [], incoming_offers: [INCOMING] },
    error: undefined,
  } as never);
  renderWithProviders(<ProfilesList />);
  expect(await screen.findByRole("heading", { level: 2, name: "Offers for you" })).toBeInTheDocument();
  expect(screen.getByText(/Ana wants to hand you the profile/)).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 2, name: "No profiles yet" })).toBeInTheDocument();
});

// Outside review 2026-12-07. The accept hook awaits a refetch of this list,
// and the refetched list no longer holds the offer, so the offer's card
// UNMOUNTS before the mutation settles. A navigate() in a per-call onSuccess
// inside that card was skipped: the accept succeeded and the user stayed put.
// The second GET below really drops the offer, so that design fails here.
it("Accept opens the profile, though the refetch removes the offer's card", async () => {
  const get = vi.spyOn(clientMod.api, "GET");
  get.mockResolvedValueOnce({
    data: { profiles: [], incoming_offers: [INCOMING] },
    error: undefined,
  } as never);
  get.mockResolvedValue({
    data: {
      profiles: [
        {
          id: 5,
          name: "Pathology AI",
          kind: "individual",
          level: null,
          areas_count: 0,
          budget_currency: null,
          description: "",
          is_owner: true,
          can_edit: true,
        },
      ],
      incoming_offers: [],
    },
    error: undefined,
  } as never);
  const post = vi.spyOn(clientMod.api, "POST").mockResolvedValue({
    data: { profile_id: 5, outgoing_lost_read: true, owner: { user_id: 2, name: "Me", email: "me@umu.se" } },
    error: undefined,
  } as never);
  renderListWithRoutes();
  await userEvent.click(await screen.findByRole("button", { name: "Accept" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith("/api/profile-offers/{offer_id}/accept", {
      params: { path: { offer_id: 11 } },
    }),
  );
  await waitFor(() => expect(screen.getByTestId("loc")).toHaveTextContent("/profiles/5"));
  // The list really was refetched (the card really went away) before the page moved.
  expect(get.mock.calls.length).toBeGreaterThanOrEqual(2);
});

it("Decline answers the offer and stays on the page", async () => {
  vi.spyOn(clientMod.api, "GET").mockResolvedValue({
    data: { profiles: [], incoming_offers: [INCOMING] },
    error: undefined,
  } as never);
  const post = vi
    .spyOn(clientMod.api, "POST")
    .mockResolvedValue({ data: { id: 11, status: "declined" }, error: undefined } as never);
  renderListWithRoutes();
  await userEvent.click(await screen.findByRole("button", { name: "Decline" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith("/api/profile-offers/{offer_id}/decline", {
      params: { path: { offer_id: 11 } },
    }),
  );
  expect(screen.getByTestId("loc")).toHaveTextContent(/^\/profiles$/);
});

it("shows the server's reason on the refused offer's card, and stays on the page", async () => {
  vi.spyOn(clientMod.api, "GET").mockResolvedValue({
    data: { profiles: [], incoming_offers: [INCOMING] },
    error: undefined,
  } as never);
  vi.spyOn(clientMod.api, "POST").mockResolvedValue({
    data: undefined,
    error: {
      error: {
        code: "conflict",
        message: "You already own a profile with this name. Rename yours, then accept.",
      },
    },
    response: { status: 409, ok: false },
  } as never);
  renderListWithRoutes();
  await userEvent.click(await screen.findByRole("button", { name: "Accept" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/rename yours, then accept/i);
  expect(screen.getByTestId("loc")).toHaveTextContent(/^\/profiles$/);
});
```

- [ ] **Step 5: Run them to see them fail**

```bash
cd $W && pnpm -C frontend exec vitest run ProfileHandoverCard IncomingOfferCard ProfilesList profiles.test 2>&1 | tail -8
```

Expected: the two new files fail to import their components; the four new ProfilesList tests fail (no
"Offers for you", no Accept or Decline button). The two new hook tests pass already (the hooks exist since Step 2).

- [ ] **Step 6: Write the two components**

Create `frontend/src/routes/ProfileHandoverCard.tsx`:

```tsx
import { Button, Card, Checkbox, Group, Stack, Text, TextInput, Title } from "@mantine/core";
import { useState } from "react";

import { ApiError } from "../api/client";
import { useOfferProfile, useWithdrawProfileOffer, type ProfileOffer } from "../api/profiles";

function lastOfferLine(o: ProfileOffer): string {
  if (o.status === "declined") return `${o.to_email} declined your offer.`;
  if (o.status === "withdrawn") return `Your offer to ${o.to_email} was withdrawn.`;
  return `${o.to_email} accepted your offer.`;
}

/** Hand this profile to someone else, as an OFFER they accept. Mounted only
 *  when the profile-detail payload says `can_edit` (owner or admin).
 *
 *  `outgoingLostRead` and `offer` are PROPS, read off `GET /api/profiles/{id}`
 *  by ProfileDetail, never a second fetch this card owns (D17: the warning
 *  must land BEFORE the act). `outgoingLostRead` already answers "would THIS
 *  caller lose read" (false for an admin), so render it as given; never
 *  re-derive "is owner" from `can_edit`, which is also true for an admin.
 *
 *  Nothing about the profile changes when an offer is sent: no navigation,
 *  and the caller stays the owner until the recipient accepts. */
export function ProfileHandoverCard({
  profileId,
  outgoingLostRead,
  offer,
}: {
  profileId: number;
  outgoingLostRead: boolean;
  offer: ProfileOffer | null;
}) {
  const send = useOfferProfile(profileId);
  const withdraw = useWithdrawProfileOffer(profileId);
  const [email, setEmail] = useState("");
  const [keepReadAccess, setKeepReadAccess] = useState(false);

  if (offer?.status === "open") {
    return (
      <Card withBorder radius="md" p="md" bg="var(--app-sidebar)" mb="md">
        <Title order={2} size="h5" mb="sm">
          Hand over this profile
        </Title>
        <Text size="sm">
          Offered to {offer.to_email}. Nothing changes until they accept: the profile stays yours.
        </Text>
        <Group gap="sm" align="center" mt="sm">
          <Button variant="default" disabled={withdraw.isPending} onClick={() => withdraw.mutate(offer.id)}>
            Withdraw offer
          </Button>
          {withdraw.isError && (
            <Text role="alert" c="red" size="sm">
              Couldn't withdraw the offer. Reload the page and try again.
            </Text>
          )}
        </Group>
      </Card>
    );
  }

  const alreadyOpen = send.error instanceof ApiError && send.error.status === 409;
  return (
    <Card withBorder radius="md" p="md" bg="var(--app-sidebar)" mb="md">
      <Title order={2} size="h5" mb="sm">
        Hand over this profile
      </Title>
      <Text size="sm" mb="sm">
        The person you name gets an offer. The profile stays yours until they accept.
      </Text>
      {offer && (
        <Text size="sm" c="dimmed" mb="sm">
          {lastOfferLine(offer)}
        </Text>
      )}
      {outgoingLostRead && (
        <Text role="alert" size="sm" c="red" mb="sm">
          If they accept, you will lose access to this profile, unless you keep read access below.
        </Text>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          send.mutate(
            { email: email.trim(), keep_read_access: keepReadAccess },
            { onSuccess: () => setEmail("") },
          );
        }}
      >
        <Stack gap="sm">
          <TextInput
            label="New owner's email"
            placeholder="colleague@umu.se"
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.currentTarget.value)}
          />
          <Checkbox
            // The server writes the viewer row for the CURRENT owner, which is
            // not the caller when an admin offers someone else's profile.
            label="Keep the current owner's read access to this profile"
            checked={keepReadAccess}
            onChange={(e) => setKeepReadAccess(e.currentTarget.checked)}
          />
          <Group gap="sm" align="center">
            <Button type="submit" disabled={send.isPending || !email.trim()}>
              Send offer
            </Button>
            {send.isError && (
              // ONE generic message for an unknown, inactive or current-owner
              // address alike: the server sends one generic 400 for all three,
              // and this must not invent a more specific one.
              <Text role="alert" c="red" size="sm">
                {alreadyOpen
                  ? "This profile already has an open offer."
                  : "Couldn't offer this profile. Check the email address and try again."}
              </Text>
            )}
          </Group>
        </Stack>
      </form>
    </Card>
  );
}
```

Create `frontend/src/routes/IncomingOfferCard.tsx`:

```tsx
import { Button, Card, Group, Text } from "@mantine/core";

import type { IncomingOffer } from "../api/profiles";

/** One open offer addressed to the caller, on their Profiles page.
 *
 *  It only SHOWS the offer and reports clicks. ProfilesList owns Accept,
 *  Decline and the navigation after an accept, because this card does not
 *  survive an accept: the accept hook awaits a refetch of the list, the
 *  refetched list no longer holds this offer, and TanStack Query skips a
 *  per-call onSuccess whose component has unmounted (outside review
 *  2026-12-07). A refused Accept shows the server's own sentence: the only
 *  refusal a recipient can fix is a name clash with one of their own
 *  profiles, which they fix by renaming theirs. */
export function IncomingOfferCard({
  offer,
  busy,
  acceptError,
  declineFailed,
  onAccept,
  onDecline,
}: {
  offer: IncomingOffer;
  busy: boolean;
  acceptError: string | null;
  declineFailed: boolean;
  onAccept: () => void;
  onDecline: () => void;
}) {
  return (
    <Card withBorder radius="md" p="md" bg="var(--app-sidebar)">
      <Text size="sm">
        {`${offer.from_name} wants to hand you the profile “${offer.profile_name}”. If you accept, you become its owner.`}
      </Text>
      <Group gap="sm" mt="sm">
        <Button size="xs" disabled={busy} onClick={onAccept}>
          Accept
        </Button>
        <Button size="xs" variant="default" disabled={busy} onClick={onDecline}>
          Decline
        </Button>
      </Group>
      {acceptError && (
        <Text role="alert" c="red" size="sm" mt="xs">
          {acceptError}
        </Text>
      )}
      {declineFailed && (
        <Text role="alert" c="red" size="sm" mt="xs">
          Couldn't decline this offer. Reload the page and try again.
        </Text>
      )}
    </Card>
  );
}
```

- [ ] **Step 7: Mount them**

In `frontend/src/routes/ProfileDetail.tsx`, change the import
`import { ProfileTransferCard } from "./ProfileTransferCard";` to
`import { ProfileHandoverCard } from "./ProfileHandoverCard";`, and the Ownership line to:

```tsx
        <details className="match-options"><summary>Ownership</summary><ProfileHandoverCard profileId={p.id} outgoingLostRead={p.outgoing_lost_read} offer={p.offer ?? null} /></details>
```

In `frontend/src/routes/ProfilesList.tsx`:

1. Change the router import to `import { Link, useNavigate } from "react-router-dom";`, change
   `import { useProfilesList } from "../api/profiles";` to
   `import { useAcceptProfileOffer, useDeclineProfileOffer, useProfilesList } from "../api/profiles";`,
   and add `import { apiErrorMessage } from "../api/client";` and
   `import { IncomingOfferCard } from "./IncomingOfferCard";`.
2. At the top of `ProfilesList()`, BEFORE `const { data, isLoading, isError } = useProfilesList();` (hooks
   must run before the early returns), add:

```tsx
  // The page, not the offer's card, owns Accept and Decline: the card is gone
  // by the time an accept settles (see IncomingOfferCard), while this page
  // stays mounted as its list refetches.
  const navigate = useNavigate();
  const accept = useAcceptProfileOffer();
  const decline = useDeclineProfileOffer();
```

3. After `const profiles = data.profiles;` add
   `const offers = data.incoming_offers ?? []; // older mocks and caches may lack it`.
4. Directly after the closing `</Group>` of the page header (before `{profiles.length === 0 ? (`), add:

```tsx
      {offers.length > 0 && (
        <Stack gap="sm" mt="lg">
          <Title order={2} size="h4">
            Offers for you
          </Title>
          {offers.map((o) => (
            <IncomingOfferCard
              key={o.id}
              offer={o}
              busy={accept.isPending || decline.isPending}
              acceptError={
                accept.isError && accept.variables === o.id
                  ? apiErrorMessage(accept.error, "Couldn't accept this offer.")
                  : null
              }
              declineFailed={decline.isError && decline.variables === o.id}
              onAccept={() =>
                accept.mutate(o.id, {
                  onSuccess: (out) => navigate(`/profiles/${out.profile_id}`),
                })
              }
              onDecline={() => decline.mutate(o.id)}
            />
          ))}
        </Stack>
      )}
```

In `frontend/src/routes/ProfileDetail.test.tsx`, the two `outgoing_lost_read` tests look for the old
card's heading and warning. Keep both tests and what they pin (the page forwards the payload's own
`outgoing_lost_read`, never `can_edit`; the negative case is the one that tells the two apart). Change only
the words they look for:

- the test name `"passes outgoing_lost_read=true through to the transfer card"` becomes
  `"passes outgoing_lost_read=true through to the handover card"`;
- in both tests, `{ name: /transfer ownership/i }` becomes `{ name: /hand over this profile/i }`;
- in both tests, `/you will lose access to this profile once it is transferred/i` becomes
  `/if they accept, you will lose access to this profile/i`;
- in the comment above them, "the transfer card" becomes "the handover card".

In `frontend/src/routes/BoardsList.test.tsx`, the comment "Same reason as ProfileTransferCard" names a
deleted file; change it to "Same reason as the profile Ownership card".

- [ ] **Step 8: Run the frontend checks**

```bash
cd $W && pnpm -C frontend test 2>&1 | tail -5
cd $W/frontend && pnpm exec tsc && pnpm run lint
cd $W && grep -rn "Transfer\|/owner\"" frontend/src --include=*.ts --include=*.tsx | grep -v schema.gen
```

Expected: all pass; `tsc` and lint exit 0; the grep prints nothing.

- [ ] **Step 9: Mutation check — an open offer hides the form**

```bash
cd $W && cp frontend/src/routes/ProfileHandoverCard.tsx /tmp/s3-card.bak
```

In `ProfileHandoverCard.tsx`, change `if (offer?.status === "open") {` to `if (false) {`.

```bash
cd $W && pnpm -C frontend exec vitest run ProfileHandoverCard > /tmp/s3-m8.log 2>&1; echo "exit=$?"; tail -5 /tmp/s3-m8.log
cd $W && cp /tmp/s3-card.bak frontend/src/routes/ProfileHandoverCard.tsx && cmp /tmp/s3-card.bak frontend/src/routes/ProfileHandoverCard.tsx && echo RESTORED
```

Expected: `exit=1` ("shows an open offer instead of the form" fails), then `RESTORED`.

Second mutation, Accept that does not move the page: in `ProfilesList.tsx`, change
`accept.mutate(o.id, {` … `})` to `accept.mutate(o.id)` (drop the options object).

```bash
cd $W && cp frontend/src/routes/ProfilesList.tsx /tmp/s3-list.bak
cd $W && pnpm -C frontend exec vitest run ProfilesList > /tmp/s3-m8b.log 2>&1; echo "exit=$?"; tail -5 /tmp/s3-m8b.log
cd $W && cp /tmp/s3-list.bak frontend/src/routes/ProfilesList.tsx && cmp /tmp/s3-list.bak frontend/src/routes/ProfilesList.tsx && echo RESTORED
```

(Make the edit between the first and second lines.) Expected: `exit=1` ("Accept opens the profile"
fails), then `RESTORED`.

- [ ] **Step 10: Commit**

The `git rm` in Step 4 already staged the two deleted files. Do not name them to `git add`: Git answers
`fatal: pathspec … did not match any files` and exits 128.

```bash
cd $W && git add frontend/src/api/schema.gen.ts frontend/src/api/profiles.ts frontend/src/api/profiles.test.tsx frontend/src/routes/ProfileHandoverCard.tsx frontend/src/routes/ProfileHandoverCard.test.tsx frontend/src/routes/IncomingOfferCard.tsx frontend/src/routes/IncomingOfferCard.test.tsx frontend/src/routes/ProfileDetail.tsx frontend/src/routes/ProfileDetail.test.tsx frontend/src/routes/ProfilesList.tsx frontend/src/routes/ProfilesList.test.tsx frontend/src/routes/BoardsList.test.tsx && git commit -m "feat(handover): the Ownership card sends and withdraws offers; the Profiles page shows offers for you

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

Frontend delta for this task: **+3** (−9 deleted with `ProfileTransferCard.test.tsx`, +6 card, +2
incoming offer, +4 list; the two hook tests are replaced one-for-one, and the two ProfileDetail tests
are changed in place).

---

### Task 6: The Create page asks how to fill the profile in; the Edit page can rename it

**Files:**
- Modify: `frontend/src/routes/ProfileNew.tsx`
- Modify: `frontend/src/routes/ProfileNew.test.tsx`
- Modify: `frontend/src/routes/ProfileEdit.tsx`, `frontend/src/routes/ProfileEdit.test.tsx` (Step 5b)

**Interfaces:**
- Consumes: `ProfileCreateBody.fill` and `ProfileUpdateBody.name` (both regenerated in Task 5).

- [ ] **Step 1: Write the failing tests**

Append to `frontend/src/routes/ProfileNew.test.tsx`:

```tsx
it("by hand: sends fill=by_hand with no publication fields, and hides that section", async () => {
  const post = vi.spyOn(clientMod.api, "POST").mockResolvedValue({ data: { id: 43 }, error: undefined } as never);
  renderNew();
  fireEvent.change(screen.getByLabelText(/profile name/i), { target: { value: "By Hand Lab" } });
  fireEvent.change(screen.getByLabelText(/member orcids/i), { target: { value: "0000-0001-2345-6789" } });
  fireEvent.click(screen.getByLabelText(/fill it in myself/i));
  expect(screen.queryByText(/publications and previous grants/i)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /create profile/i }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(
      "/api/profiles",
      expect.objectContaining({
        body: expect.objectContaining({
          name: "By Hand Lab",
          fill: "by_hand",
          orcids: "",
          names_affiliations: "",
          pasted_grants: "",
        }),
      }),
    ),
  );
  await waitFor(() => expect(screen.getByTestId("loc")).toHaveTextContent("/profiles/43/edit"));
});

it("drafting stays the default", async () => {
  const post = vi.spyOn(clientMod.api, "POST").mockResolvedValue({ data: { id: 44 }, error: undefined } as never);
  renderNew();
  expect(screen.getByLabelText(/draft it for me/i)).toBeChecked();
  expect(screen.getByText(/publications and previous grants/i)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(/profile name/i), { target: { value: "Drafted Lab" } });
  fireEvent.click(screen.getByRole("button", { name: /create profile/i }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(
      "/api/profiles",
      expect.objectContaining({ body: expect.objectContaining({ fill: "draft" }) }),
    ),
  );
});
```

The first test types an ORCID before switching to "by hand", which is exactly the case that must not
send it (the server would refuse it with a 400). The ORCID field sits inside a closed `<details>`
(`ProfileOptions`); jsdom keeps a closed `<details>`' children in the DOM, so `getByLabelText` finds it.

- [ ] **Step 2: Run them to see them fail**

```bash
cd $W && pnpm -C frontend exec vitest run ProfileNew 2>&1 | tail -5
```

Expected: 2 failed (no radio).

- [ ] **Step 3: Add the choice**

In `frontend/src/routes/ProfileNew.tsx`:

1. Add `Radio` to the `@mantine/core` import.
2. After the `struct` state, add:
   `const [fill, setFill] = useState<"draft" | "by_hand">("draft");`
3. In `submit`, build the body as:

```tsx
    const byHand = fill === "by_hand";
    const body: ProfileCreateBody = {
      name, kind, level: "", fill,
      // Only drafting reads these; the server refuses them on a by-hand create.
      orcids: byHand ? "" : orcids,
      names_affiliations: byHand ? "" : namesAffiliations,
      pasted_grants: byHand ? "" : pastedGrants,
      mission_text: missionText, ...struct,
    };
```

4. Directly after the "Profile type" `NativeSelect`, add:

```tsx
          <Radio.Group
            label="How should the profile be filled in?"
            value={fill}
            onChange={(v) => setFill(v === "by_hand" ? "by_hand" : "draft")}
          >
            <Stack gap={4} mt={4}>
              <Radio value="draft" label="Draft it for me from my publications and text" />
              <Radio value="by_hand" label="I'll fill it in myself" />
            </Stack>
          </Radio.Group>
```

5. Change the "What do you research?" textarea to add a description that depends on the choice:

```tsx
          <Textarea label="What do you research?" rows={4}
                    description={fill === "by_hand"
                      ? "This becomes the profile's description. You can edit it after."
                      : "Used, with your publications, to draft the description."}
                    value={missionText} onChange={(e) => setMissionText(e.currentTarget.value)} />
```

6. Wrap the `<ProfileOptions title="Publications and previous grants">…</ProfileOptions>` block in
   `{fill === "draft" && ( … )}`.

- [ ] **Step 4: Run the frontend checks**

```bash
cd $W && pnpm -C frontend test 2>&1 | tail -5
cd $W/frontend && pnpm exec tsc && pnpm run lint
```

Expected: all pass, exit 0.

- [ ] **Step 5: Mutation check — by hand must blank the publication fields**

```bash
cd $W && cp frontend/src/routes/ProfileNew.tsx /tmp/s3-new.bak
```

In `ProfileNew.tsx`, change `orcids: byHand ? "" : orcids,` to `orcids,`.

```bash
cd $W && pnpm -C frontend exec vitest run ProfileNew > /tmp/s3-m9.log 2>&1; echo "exit=$?"; tail -5 /tmp/s3-m9.log
cd $W && cp /tmp/s3-new.bak frontend/src/routes/ProfileNew.tsx && cmp /tmp/s3-new.bak frontend/src/routes/ProfileNew.tsx && echo RESTORED
```

Expected: `exit=1`, then `RESTORED`.

- [ ] **Step 5b: The Edit page can rename the profile**

Append to `frontend/src/routes/ProfileEdit.test.tsx`:

```tsx
it("renames: the name box is pre-filled, and its value is sent with the rest", async () => {
  const put = vi.spyOn(clientMod.api, "PUT").mockResolvedValue({ data: { id: 5 }, error: undefined } as never);
  renderEdit();
  const name = await screen.findByLabelText(/profile name/i);
  expect(name).toHaveValue("Lab");
  fireEvent.change(name, { target: { value: "Lab (old)" } });
  fireEvent.click(screen.getByRole("button", { name: /save preferences/i }));
  await waitFor(() =>
    expect(put).toHaveBeenCalledWith(
      "/api/profiles/{profile_id}",
      expect.objectContaining({ body: expect.objectContaining({ name: "Lab (old)" }) }),
    ),
  );
});

it("shows the server's own words when a rename clashes", async () => {
  vi.spyOn(clientMod.api, "PUT").mockResolvedValue({
    data: undefined,
    error: { error: { code: "conflict", message: "profile name already exists" } },
    response: { status: 409, ok: false },
  } as never);
  renderEdit();
  fireEvent.change(await screen.findByLabelText(/profile name/i), { target: { value: "Taken" } });
  fireEvent.click(screen.getByRole("button", { name: /save preferences/i }));
  // Exact text: the old display showed ApiError.message, which is "conflict: profile name already exists".
  expect(await screen.findByText("profile name already exists")).toBeInTheDocument();
});
```

Run `cd $W && pnpm -C frontend exec vitest run ProfileEdit.test 2>&1 | tail -5`. Expected: the two new tests
fail (no "Profile name" box).

Then in `frontend/src/routes/ProfileEdit.tsx`:

1. Add `import { apiErrorMessage } from "../api/client";`.
2. Directly above `const [level, setLevel] = useState(p.level ?? "");`, add
   `const [name, setName] = useState(p.name);`.
3. In `submit`, change `description, level, budget_min: budgetMin,` to
   `name, description, level, budget_min: budgetMin,`.
4. Directly above `<Textarea label="Description" rows={6}`, add:

```tsx
            <TextInput label="Profile name" maxLength={200} value={name}
                       onChange={(e) => setName(e.currentTarget.value)} />
```

5. Change `{(update.error as Error | null)?.message ?? "Couldn't save."}` to
   `{apiErrorMessage(update.error, "Couldn't save.")}`, so the reader sees the server's sentence, not
   the machine code in front of it.

Run `cd $W && pnpm -C frontend exec vitest run ProfileEdit 2>&1 | tail -5`. Expected: all pass, the two
new tests included.

Mutation check — the name must be sent:

```bash
cd $W && cp frontend/src/routes/ProfileEdit.tsx /tmp/s3-edit.bak
```

In `submit`, change `name, description, level,` back to `description, level,`.

```bash
cd $W && pnpm -C frontend exec vitest run ProfileEdit.test > /tmp/s3-m9b.log 2>&1; echo "exit=$?"; tail -5 /tmp/s3-m9b.log
cd $W && cp /tmp/s3-edit.bak frontend/src/routes/ProfileEdit.tsx && cmp /tmp/s3-edit.bak frontend/src/routes/ProfileEdit.tsx && echo RESTORED
```

Expected: `exit=1` ("renames: the name box is pre-filled" fails), then `RESTORED`.

- [ ] **Step 6: Commit**

```bash
cd $W && git add frontend/src/routes/ProfileNew.tsx frontend/src/routes/ProfileNew.test.tsx frontend/src/routes/ProfileEdit.tsx frontend/src/routes/ProfileEdit.test.tsx && git commit -m "feat(profiles): the Create page offers 'I'll fill it in myself'; the Edit page can rename

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

Frontend delta for this task: **+4** (+2 ProfileNew, +2 ProfileEdit).

---

### Task 7: Whole-suite check and hand-back

**Files:** possibly `coverage-floors.json`, only if the floor script names a package without a floor.

- [ ] **Step 1: Full backend suite**

```bash
cd $W && uv run pytest -n 16 --dist loadfile -q 2>&1 | tail -3 ; echo "exit=${PIPESTATUS[0]}"
```

Expected: `exit=0`, `0 skipped`, `0 xfailed`, and the pass count = Task 0's count **+ 23** (Task 1: +6,
Task 2: +14, Task 3: −6, Task 3b: +4, Task 4: +5). The frontend count is Task 0's **+ 7** (Task 5: +3,
Task 6: +4).
If a delta differs, count with `uv run pytest --collect-only -q <files> | tail -1` and explain the
difference; never adjust the number to fit.

- [ ] **Step 2: Types and lint**

```bash
cd $W && uv run mypy && uv run ruff check src tests alembic
cd $W/frontend && pnpm exec tsc && pnpm run lint
```

- [ ] **Step 3: Coverage floors** (README "Tests and checks")

```bash
cd $W && uv run pytest -n 16 --dist loadfile --cov --cov-report=json:coverage.json -q 2>&1 | tail -2
cd $W && uv run python scripts/check_coverage_floors.py --section backend --report coverage.json; echo "exit=$?"
cd $W && pnpm -C frontend run test:coverage >/dev/null && uv run python scripts/check_coverage_floors.py --section frontend --report frontend/coverage/coverage-summary.json; echo "exit=$?"
```

Expected: both `exit=0`. Never use `--update`. If a floor fails, add tests for the uncovered lines it
names.

- [ ] **Step 4: Hand back to the user**

Report in plain words: what was built, the backend and frontend deltas, the mutation results by name
(Task 1: 1, Task 2: 3, Task 3: 3 plus the inverse of E, Task 3b: 1, Task 4: 1, Task 5: 2, Task 6: 2), and the
departures from the spec listed at the top of this plan. Say that the next live restart will run
migration 0088 as well as 0086 and 0087. Do not merge, push or deploy. The branch is
`feat/per-user-keys-s3` in `.worktrees/per-user-keys-s3`.

## Spec coverage (self-review)

| Spec requirement (Part 3, contract tests 3 and 10, build-order slice 3) | Task |
|---|---|
| Owner or admin offers to an active user by email; one generic 400 for unknown/inactive/ineligible | 2 |
| Nothing changes yet; sender stays owner | 2 (test), 3 (decline, withdraw) |
| One open offer per profile; sender or admin can withdraw | 1, 2 |
| Recipient sees the offer on their Profiles page with Accept and Decline | 3 (list), 5 (UI) |
| On Accept, ownership moves in one transaction | 3 |
| Recipient with no working key can still accept | 3 (no key check on Accept); the "matching will pause" sentence is slice 4 (departure 1) |
| A rating in flight finishes on the old owner's key | slice 4 (no owner keys are used yet) |
| Name clash checked at accept time and told to the recipient; sender sees only offered/accepted/declined/withdrawn | 3 (gate 11), 5 |
| The recipient can rename theirs and then accept the same offer | 3b, 6 |
| Old owner disabled while an offer waits: matching pauses | slice 4 (pre-flight) |
| Contract test 3, ownership half: an offer moves nothing; Accept moves it; Decline and Withdraw change nothing | 2, 3 |
| No key yet: create a profile by hand, no bootstrap job, editable at once | 4, 6 |
| Contract test 10 | 4 |
| "Draft from my publications" needs a working key, payer stored on the job | slice 5 (departure 3) |
| "Add your Anthropic key in Settings to start matching." | slice 4 (departure 2) |
| Offer text with $X / $Y | slice 4 (departure 1) |
