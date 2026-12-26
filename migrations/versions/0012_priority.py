"""Release inventory, reviewed advisory versions and patch tickets.

릴리스 목록, 검토한 공지 버전과 패치 티켓을 관리한다."""

import sqlalchemy as sa
from alembic import op

from CCE.db_types import TIMESTAMP

revision = "0012"
down_revision = "0011"


def upgrade():
    op.create_table(
        "installed_release",
        sa.Column(
            "asset_id", sa.Integer(), sa.ForeignKey("asset_info.id"), primary_key=True
        ),
        sa.Column("product", sa.String(200), primary_key=True),
    )
    op.create_index("ix_installed_release_product", "installed_release", ["product"])
    op.create_table(
        "advisory_release",
        sa.Column("cve_id", sa.String(40), sa.ForeignKey("cve.id"), primary_key=True),
        sa.Column("product", sa.String(200), primary_key=True),
        sa.Column("revision", TIMESTAMP, nullable=False),
    )
    op.create_index("ix_advisory_release_product", "advisory_release", ["product"])
    op.create_table(
        "patch_issue",
        sa.Column(
            "request_id",
            sa.Integer(),
            sa.ForeignKey("patch_request.id"),
            primary_key=True,
        ),
        sa.Column("provider", sa.String(8), primary_key=True),
        sa.Column("destination", sa.String(180), nullable=False),
        sa.Column("reference", sa.String(40)),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("updated", TIMESTAMP, nullable=False),
    )


def downgrade():
    op.drop_table("patch_issue")
    op.drop_table("advisory_release")
    op.drop_table("installed_release")
