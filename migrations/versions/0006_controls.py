"""Freeze control mappings per checklist before applying them to new uploads.

새 업로드에 적용하기 전에 점검 기준별 통제 항목 매핑을 고정한다."""

import sqlalchemy as sa
from alembic import op

from CCE.db_types import TIMESTAMP

revision = "0006"
down_revision = "0005"


def upgrade():
    op.add_column("checklist", sa.Column("published_at", TIMESTAMP))
    op.add_column(
        "upload_file",
        sa.Column(
            "controls_applied", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.create_table(
        "control_mapping",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "checklist_id", sa.Integer(), sa.ForeignKey("checklist.id"), nullable=False
        ),
        sa.Column("framework", sa.String(32), nullable=False),
        sa.Column("edition", sa.String(32), nullable=False),
        sa.Column("code", sa.String(48), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("item_id", sa.String(10), nullable=False),
        sa.UniqueConstraint(
            "checklist_id",
            "framework",
            "edition",
            "code",
            "item_id",
            name="uq_control_item",
        ),
    )


def downgrade():
    op.drop_table("control_mapping")
    op.drop_column("upload_file", "controls_applied")
    op.drop_column("checklist", "published_at")
