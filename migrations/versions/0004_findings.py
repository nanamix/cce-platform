"""Keep remediation history independent of the raw report retention window.

원본 보고서 보존 기간과 별도로 조치 이력을 유지한다."""

import sqlalchemy as sa
from alembic import op

from CCE.db_types import LONG_TEXT, STRING, TIMESTAMP

revision = "0004"
down_revision = "0003"


def upgrade():
    op.add_column("upload_file", sa.Column("checked_at", TIMESTAMP))
    op.create_table(
        "finding",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "asset_id", sa.Integer(), sa.ForeignKey("asset_info.id"), nullable=False
        ),
        sa.Column(
            "checklist_id", sa.Integer(), sa.ForeignKey("checklist.id"), nullable=False
        ),
        sa.Column("item_id", sa.String(10), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("severity", sa.String(12), nullable=False),
        sa.Column("assignee", STRING, sa.ForeignKey("user.id")),
        sa.Column("due", sa.Date()),
        sa.Column("exception_until", sa.Date()),
        sa.Column("last_weak", TIMESTAMP, nullable=False),
        sa.Column("review_at", TIMESTAMP),
        sa.Column("resolved_at", TIMESTAMP),
        sa.Column("recurrences", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.UniqueConstraint(
            "asset_id", "checklist_id", "item_id", name="uq_finding_item"
        ),
    )
    op.create_index("ix_finding_queue", "finding", ["state", "due"])
    op.create_index("ix_finding_assignee", "finding", ["assignee"])
    op.create_table(
        "finding_event",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "finding_id", sa.Integer(), sa.ForeignKey("finding.id"), nullable=False
        ),
        sa.Column("created", TIMESTAMP, nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("note", LONG_TEXT),
        sa.Column("evidence", LONG_TEXT),
        sa.Column(
            "report_id",
            sa.Integer(),
            sa.ForeignKey("upload_file.id", ondelete="SET NULL"),
        ),
        sa.Column("checked_at", TIMESTAMP),
    )
    op.create_index("ix_finding_event_finding_id", "finding_event", ["finding_id"])
    op.create_index("ix_finding_event_report_id", "finding_event", ["report_id"])


def downgrade():
    op.drop_table("finding_event")
    op.drop_table("finding")
    op.drop_column("upload_file", "checked_at")
