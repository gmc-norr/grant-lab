"""user_api_keys: users' own provider API keys, envelope-encrypted

Revision ID: 0086
Revises: 0085

Spec docs/superpowers/specs/2026-12-03-per-user-keys-hosted-ranking-design.md,
Part 1. One row per user. The plaintext is never stored: `ciphertext` is
AES-GCM under a per-row data key, and `wrapped_data_key` is that data key
wrapped by the master key named in `kek_id`.

`version` comes from its own sequence, not from a per-row counter, so a key
saved after a delete never gets a number an earlier key had.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE user_api_keys_version_seq")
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
        sa.Column(
            "version",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("nextval('user_api_keys_version_seq')"),
        ),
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
    op.execute("DROP SEQUENCE user_api_keys_version_seq")
