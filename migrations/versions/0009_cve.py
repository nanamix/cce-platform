"""Public NVD metadata and a checkpoint independent of application findings.

공개 NVD 메타데이터와 애플리케이션 조치 내역에서 독립된 동기화 지점을 관리한다."""

import sqlalchemy as sa
from alembic import op

from CCE.db_types import TIMESTAMP

revision = "0009"
down_revision = "0008"


def upgrade():
    op.create_table(
        "cve",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("status", sa.String(48), nullable=False),
        sa.Column("published", TIMESTAMP, nullable=False),
        sa.Column("modified", TIMESTAMP, nullable=False),
        sa.Column("cvss", sa.String(8)),
        sa.Column("score", sa.Integer()),
        sa.Column("severity", sa.String(12), nullable=False),
        sa.Column("kev", sa.Date()),
    )
    op.create_index("ix_cve_modified", "cve", ["modified"])
    op.create_index("ix_cve_severity", "cve", ["severity"])
    op.create_table(
        "cve_sync",
        sa.Column("id", sa.String(8), primary_key=True),
        sa.Column("since", TIMESTAMP, nullable=False),
        sa.Column("through", TIMESTAMP, nullable=False),
        sa.Column("completed", TIMESTAMP, nullable=False),
    )


def downgrade():
    op.drop_table("cve_sync")
    op.drop_table("cve")
