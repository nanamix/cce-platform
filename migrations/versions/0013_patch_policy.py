"""Additional P1 reviewer and bounded exceptions for pending patches."""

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
