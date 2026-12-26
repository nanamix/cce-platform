"""Preserve SLA deadlines and completed-month summaries.

SLA 기한과 마감된 월별 집계를 보존한다."""

import sqlalchemy as sa
from alembic import op

from CCE.db_types import TIMESTAMP

revision = "0011"
down_revision = "0010"


def upgrade():
    op.add_column("finding", sa.Column("sla_due", sa.Date()))
    op.add_column("finding_event", sa.Column("sla_due", sa.Date()))
    op.execute(
        "UPDATE finding SET sla_due = due WHERE state <> 'closed' AND due IS NOT NULL"
    )
    op.create_table(
        "sla_policy",
        sa.Column("name", sa.String(16), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        *(
            sa.Column(level, sa.Integer(), nullable=False)
            for level in ("critical", "high", "medium", "low")
        ),
    )
    op.create_table(
        "monthly_report",
        sa.Column("month", sa.String(7), primary_key=True),
        sa.Column("created", TIMESTAMP, nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
    )
    op.create_index("ix_patch_event_created", "patch_event", ["created"])


def downgrade():
    op.drop_index("ix_patch_event_created", table_name="patch_event")
    op.drop_table("monthly_report")
    op.drop_table("sla_policy")
    op.drop_column("finding_event", "sla_due")
    op.drop_column("finding", "sla_due")
