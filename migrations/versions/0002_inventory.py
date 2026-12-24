"""Link a report to a single inventory item and preserve matching decisions."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    op.add_column("asset_info", sa.Column("hostname", sa.String(253)))
    op.create_index("ix_asset_match", "asset_info", ["platform", "ip_address"])
    op.execute(
        "ALTER TABLE upload_file ADD COLUMN asset_id INTEGER REFERENCES asset_info(id)"
    )
    op.add_column("upload_file", sa.Column("hostname", sa.String(253)))
    op.add_column(
        "upload_file",
        sa.Column(
            "match_status", sa.String(16), nullable=False, server_default="pending"
        ),
    )
    op.add_column("upload_file", sa.Column("profile", sa.String(32)))
    op.create_index("ix_upload_owner_time", "upload_file", ["reg_name", "upload_time"])
    op.create_index("ix_upload_file_asset_id", "upload_file", ["asset_id"])
    op.create_index(
        "ix_upload_record_upload_file_id", "upload_record", ["upload_file_id"]
    )


def downgrade():
    op.drop_index("ix_upload_record_upload_file_id", table_name="upload_record")
    op.drop_index("ix_upload_file_asset_id", table_name="upload_file")
    op.drop_index("ix_upload_owner_time", table_name="upload_file")
    for name in ("profile", "match_status", "hostname", "asset_id"):
        op.drop_column("upload_file", name)
    op.drop_index("ix_asset_match", table_name="asset_info")
    op.drop_column("asset_info", "hostname")
