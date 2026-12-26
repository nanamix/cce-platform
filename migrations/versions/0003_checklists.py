"""Preserve the exact checklist version chosen by the operator.

운영자가 선택한 점검 기준의 정확한 버전을 보존한다."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade():
    op.create_table(
        "checklist",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("version", sa.String(32), nullable=False),
        sa.UniqueConstraint("platform", "name", "version", name="uq_checklist_version"),
    )
    if op.get_bind().dialect.name == "mysql":
        op.add_column("upload_file", sa.Column("checklist_id", sa.Integer()))
        op.create_foreign_key(
            "fk_upload_checklist", "upload_file", "checklist", ["checklist_id"], ["id"]
        )
    else:
        op.execute(
            "ALTER TABLE upload_file ADD COLUMN checklist_id INTEGER REFERENCES checklist(id)"
        )


def downgrade():
    if op.get_bind().dialect.name == "mysql":
        op.drop_constraint("fk_upload_checklist", "upload_file", type_="foreignkey")
    op.drop_column("upload_file", "checklist_id")
    op.drop_table("checklist")
