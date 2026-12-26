"""Scheduled uploads, notification receipts and event-time severity.

예약 업로드, 알림 수신 기록 및 이벤트 발생 시점의 심각도를 관리한다."""

import sqlalchemy as sa
from alembic import op

from CCE.db_types import TIMESTAMP

revision = "0007"
down_revision = "0006"


def upgrade():
    op.add_column("finding_event", sa.Column("severity", sa.String(12)))
    op.create_index("ix_event_created", "finding_event", ["created"])
    op.create_table(
        "agent_schedule",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "asset_id", sa.Integer(), sa.ForeignKey("asset_info.id"), nullable=False
        ),
        sa.Column(
            "checklist_id", sa.Integer(), sa.ForeignKey("checklist.id"), nullable=False
        ),
        sa.Column("credential", sa.String(64), unique=True, nullable=False),
        sa.Column("hours", sa.Integer(), nullable=False),
        sa.Column("started", TIMESTAMP, nullable=False),
        sa.Column("expires", TIMESTAMP, nullable=False),
        sa.Column("last_checked", TIMESTAMP),
        sa.Column("last_digest", sa.String(64)),
        sa.UniqueConstraint("asset_id", "checklist_id", name="uq_agent_scope"),
    )
    op.create_table(
        "delivery",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("channel", sa.String(12), primary_key=True),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("updated", TIMESTAMP, nullable=False),
    )


def downgrade():
    op.drop_table("delivery")
    op.drop_table("agent_schedule")
    op.drop_index("ix_event_created", table_name="finding_event")
    op.drop_column("finding_event", "severity")
