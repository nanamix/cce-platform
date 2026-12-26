"""Bind dedicated databases to a tenant and support signed audit events.

전용 DB를 테넌트에 연결하고 서명된 감사 이벤트를 지원한다."""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"


def upgrade():
    op.create_table(
        "tenant_binding",
        sa.Column("slot", sa.String(8), primary_key=True),
        sa.Column("tenant", sa.String(48), nullable=False),
    )
    op.add_column("audit_event", sa.Column("mac", sa.String(64)))


def downgrade():
    op.drop_column("audit_event", "mac")
    op.drop_table("tenant_binding")
