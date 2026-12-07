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
