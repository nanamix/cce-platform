"""Asset-specific change approvals and channel-specific critical CVE deliveries.

자산별 변경 승인과 채널별 긴급 CVE 전송을 관리한다."""

import sqlalchemy as sa
from alembic import op

from CCE.db_types import LONG_TEXT, STRING, TIMESTAMP

revision = "0010"
down_revision = "0009"


def upgrade():
    op.create_table(
        "patch_request",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("cve_id", sa.String(40), sa.ForeignKey("cve.id"), nullable=False),
        sa.Column(
            "asset_id", sa.Integer(), sa.ForeignKey("asset_info.id"), nullable=False
        ),
        sa.Column("requester", STRING, sa.ForeignKey("user.id"), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("active", sa.Boolean()),
        sa.Column("reviewed_revision", TIMESTAMP, nullable=False),
        sa.Column("updated", TIMESTAMP, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.UniqueConstraint("cve_id", "asset_id", "active", name="uq_active_patch"),
    )
    op.create_index("ix_patch_request_asset_id", "patch_request", ["asset_id"])
    op.create_index("ix_patch_request_requester", "patch_request", ["requester"])
    op.create_table(
        "patch_event",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "request_id",
            sa.Integer(),
            sa.ForeignKey("patch_request.id"),
            nullable=False,
        ),
        sa.Column("actor", STRING, nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("created", TIMESTAMP, nullable=False),
        sa.Column("revision", TIMESTAMP, nullable=False),
        sa.Column("note", LONG_TEXT, nullable=False),
    )
    op.create_index("ix_patch_event_request_id", "patch_event", ["request_id"])
    op.create_table(
        "cve_alert",
        sa.Column("cve_id", sa.String(40), sa.ForeignKey("cve.id"), primary_key=True),
        sa.Column("channel", sa.String(12), primary_key=True),
        sa.Column("revision", TIMESTAMP, primary_key=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("updated", TIMESTAMP, nullable=False),
    )
    op.create_index("ix_cve_alert_queue", "cve_alert", ["channel", "state", "updated"])


def downgrade():
    op.drop_table("cve_alert")
    op.drop_table("patch_event")
    op.drop_table("patch_request")
