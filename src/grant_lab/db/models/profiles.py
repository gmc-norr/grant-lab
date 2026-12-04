"""A research profile, who may read it, and who is subscribed to it."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from grant_lab.db.base import Base


class ProfileKind(enum.StrEnum):
    ORGANIZATIONAL_UNIT = "organizational_unit"
    INDIVIDUAL = "individual"


class ProfileLevel(enum.StrEnum):
    LAB = "lab"
    GROUP = "group"
    DEPARTMENT = "department"
    CLINIC = "clinic"
    INSTITUTION = "institution"
    OTHER = "other"


class Profile(Base):
    __tablename__ = "profiles"
    __table_args__ = (
        # Partial UNIQUE on active names, scoped to the OWNER. Inactive
        # profiles (is_active=false) can reuse the name -- that's why it's
        # partial. See alembic/versions/0009_* and 0076_*.
        #
        # Still also the race closer 0009 added it for: the create handler
        # pre-checks in one session block and inserts in a later one, so the
        # index -- not the pre-check -- is what actually refuses a duplicate.
        #
        # `created_by` is in the key because a GLOBAL unique active name made
        # creation an existence oracle: POST a guessed name, read the 409, and
        # you have confirmed a private profile you cannot read. Note the oracle
        # lived HERE, not in the handler -- web/api/profiles.py:448-449 turns
        # this index's IntegrityError into the very same 409 the pre-check
        # raises, so scoping that pre-check alone changed nothing observable.
        # The 409 can now only ever name a profile the caller already owns.
        Index(
            "uq_profiles_active_owner_name",
            "created_by",
            "name",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        # Mirror migration 0007's embedding constraints/indexes in the ORM so
        # the model stays the source of truth (autogenerate parity).
        CheckConstraint(
            "(embedding IS NULL) = (embedding_model IS NULL)",
            name="ck_profiles_embedding_model_paired",
        ),
        Index(
            "ix_profiles_embedding_null",
            "id",
            postgresql_where=text("embedding IS NULL"),
        ),
        CheckConstraint(
            "kind IN ('organizational_unit','individual')",
            name="ck_profiles_kind",
        ),
        CheckConstraint(
            "level IS NULL OR level IN ('lab','group','department','clinic','institution','other')",
            name="ck_profiles_level",
        ),
        CheckConstraint(
            "visibility IN ('private','org')",
            name="ck_profiles_visibility",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    level: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_profile_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("profiles.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    structured: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    # ISO 4217. NULL = unknown — v2's budget gate treats NULL as no penalty.
    budget_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(1024),
        nullable=True,
    )
    embedding_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What `embedding` describes: "v2:" + sha256 of build_profile_text(self).
    # Moves with `embedding` and `embedding_model` in every branch of
    # refresh_profile_embedding. NULL means unknown -> the daily tick treats
    # the row as stale and re-embeds it.
    #
    # NOT covered by ck_profiles_embedding_model_paired, and must not be: on
    # deploy every existing row has a vector and a NULL fingerprint, so a
    # paired constraint would fail migration 0075.
    embedding_fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 'org'  -- every active user may read it. The DEFAULT, so migration 0070 is
    #           a no-op for existing rows and nobody's Monday changes.
    # 'private' -- owner, admins and explicit profile_viewers rows only.
    # String + CHECK rather than a native enum: matches ck_profiles_kind two
    # constraints up and ck_ranking_remote_attempts_outcome, and avoids ALTER
    # TYPE if a third value ever appears.
    visibility: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=text("'org'")
    )


class ProfileViewer(Base):
    """A user the profile's owner has explicitly let read it.

    Deliberately identical in shape to workspace_viewers (migration 0015): same
    composite PK, same CASCADEs, same added_at. The read predicate in
    web/profile_access.py has the same owner-or-viewer shape for the same
    reason -- spec 4.3 requires that no second permission model appears, and
    boards are built on the profile rule.

    Absence of a row is not "no access": visibility='org' and is_admin both grant
    reading without one, and the OWNER never has a row. See readable_profile_ids().
    """

    __tablename__ = "profile_viewers"

    profile_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("profiles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class Subscription(Base):
    __tablename__ = "subscriptions"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    profile_id: Mapped[int] = mapped_column(
        ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True
    )
    digest_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    # SEPARATE from digest_enabled, deliberately. digest_enabled is read at
    # digest/assemble.py:95 to decide whether a profile's ranked calls appear in
    # the weekly email. Muting a weekly summary must not also mute the alert that
    # a public corridor screen has gone underfull -- a different thing with a
    # different urgency (decisions note D9, plan Open-1).
    #
    # server_default is load-bearing: scripts/seed_dev_data.py:328 inserts a
    # Subscription with only user_id and profile_id, so without it every seeded
    # profile would silently opt out of board alerts.
    board_alerts_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProfileBootstrapJob(Base):
    __tablename__ = "profile_bootstrap_jobs"
    __table_args__ = (
        UniqueConstraint("profile_id", name="uq_profile_bootstrap_jobs_profile"),
        CheckConstraint(
            "status IN ('queued','running','done','failed')",
            name="ck_profile_bootstrap_jobs_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    profile_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # CLEARED on terminal completion
    seed: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    pubmed_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    publications_fetched: Mapped[int | None] = mapped_column(Integer, nullable=True)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProfileExcludedSource(Base):
    """A funder (source) switched OFF for one profile.

    Per-user keys spec, Part 2 "Funder choice": a profile stores only the
    sources it has switched off, so a source added later is on for every
    profile with no backfill. A row table, not a list column on `profiles`:
    writing any column of `profiles` fires its `onupdate` and moves
    `updated_at`, which the freshness rule's legacy arm reads
    (ranking/freshness.py), so a funder switch would make that profile's
    legacy-stamped pairs due again.
    """

    __tablename__ = "profile_excluded_sources"

    profile_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
