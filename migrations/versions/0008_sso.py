"""Explicit SSO identity bindings and short-lived, single-use challenges."""

import sqlalchemy as sa
from alembic import op

from CCE.db_types import STRING, TIMESTAMP

revision = "0008"
down_revision = "0007"


def upgrade():
    op.create_table(
        "sso_identity",
        sa.Column("provider", sa.String(16), primary_key=True),
        sa.Column("identity", sa.String(64), primary_key=True),
        sa.Column(
            "user_id",
            STRING,
            sa.ForeignKey("user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint("user_id", "provider", name="uq_sso_user_provider"),
    )
    op.create_table(
        "sso_ticket",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("expires", TIMESTAMP, nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
    )
    op.create_index("ix_sso_ticket_expires", "sso_ticket", ["expires"])


def downgrade():
    op.drop_table("sso_ticket")
    op.drop_table("sso_identity")
