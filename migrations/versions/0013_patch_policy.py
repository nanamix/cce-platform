"""Additional P1 reviewer and bounded exceptions for pending patches.

P1 추가 검토자와 대기 중인 패치의 기한이 있는 예외를 관리한다."""

import sqlalchemy as sa
from alembic import op

from CCE.db_types import STRING

revision = "0013"
down_revision = "0012"


def upgrade():
    op.add_column("patch_request", sa.Column("first_approver", STRING))
    op.add_column("patch_request", sa.Column("deferred_until", sa.Date()))


def downgrade():
    op.drop_column("patch_request", "deferred_until")
    op.drop_column("patch_request", "first_approver")
