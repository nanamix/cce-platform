"""Opt-in TOTP enrollment and session invalidation for role changes.

선택적 TOTP 등록과 역할 변경 시 세션 무효화를 지원한다."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade():
    op.add_column("user", sa.Column("otp_token", sa.LargeBinary()))
    op.add_column("user", sa.Column("otp_step", sa.BigInteger()))
    op.add_column(
        "user",
        sa.Column("access_version", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade():
    for name in ("access_version", "otp_step", "otp_token"):
        op.drop_column("user", name)
