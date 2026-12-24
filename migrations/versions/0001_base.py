import sqlalchemy as sa
from alembic import op

from CCE.db_types import LONG_TEXT, STRING, TIMESTAMP

revision = "0001"
down_revision = None


def upgrade():
    op.create_table(
        "asset_info",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("asset_type", sa.String(length=20), nullable=False),
        sa.Column("ip_address", sa.String(length=45), nullable=False),
        sa.Column("platform", sa.String(length=20), nullable=False),
        sa.Column("purpose", sa.String(length=100), nullable=True),
        sa.Column("manager_main", sa.String(length=50), nullable=True),
        sa.Column("manager_sub", sa.String(length=50), nullable=True),
        sa.Column("memo", LONG_TEXT, nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "audit_event",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created", TIMESTAMP, nullable=False),
        sa.Column("action", sa.String(length=48), nullable=False),
        sa.Column("status", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=True),
        sa.Column("source", sa.String(length=64), nullable=True),
        sa.Column("target", sa.String(length=96), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_audit_event_created"), "audit_event", ["created"], unique=False
    )
    op.create_table(
        "dept",
        sa.Column("dept", STRING, nullable=False),
        sa.Column("dept_name", STRING, nullable=False),
        sa.Column("up_dept", STRING, nullable=False),
        sa.PrimaryKeyConstraint("dept"),
    )
    op.create_table(
        "login_attempt",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("account", sa.String(length=64), nullable=False),
        sa.Column("timestamp", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_login_attempt_account"), "login_attempt", ["account"], unique=False
    )
    op.create_index(
        op.f("ix_login_attempt_source"), "login_attempt", ["source"], unique=False
    )
    op.create_index(
        op.f("ix_login_attempt_timestamp"), "login_attempt", ["timestamp"], unique=False
    )
    op.create_table(
        "upload_file",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("filename", STRING, nullable=True),
        sa.Column("upload_time", TIMESTAMP, nullable=True),
        sa.Column("systems", STRING, nullable=True),
        sa.Column("reg_name", STRING, nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("filename"),
    )
    op.create_table(
        "user",
        sa.Column("id", STRING, nullable=False),
        sa.Column("lv", sa.Integer(), nullable=True),
        sa.Column("passwd", STRING, nullable=False),
        sa.Column("lastlogin", TIMESTAMP, nullable=True),
        sa.Column("dept", STRING, nullable=True),
        sa.Column("dept_name", STRING, nullable=True),
        sa.Column("up_dept", STRING, nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "ip_address",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("upload_file_id", sa.Integer(), nullable=False),
        sa.Column("ip", STRING, nullable=False),
        sa.ForeignKeyConstraint(
            ["upload_file_id"],
            ["upload_file.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "upload_record",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("upload_file_id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.String(length=10), nullable=False),
        sa.Column("result", sa.String(length=20), nullable=False),
        sa.Column("comment", LONG_TEXT, nullable=True),
        sa.Column("data", LONG_TEXT, nullable=True),
        sa.Column("ip", STRING, nullable=False),
        sa.Column("reg_name", STRING, nullable=True),
        sa.ForeignKeyConstraint(
            ["upload_file_id"],
            ["upload_file.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade():
    op.drop_table("upload_record")
    op.drop_table("ip_address")
    op.drop_table("user")
    op.drop_table("upload_file")
    op.drop_index(op.f("ix_login_attempt_timestamp"), table_name="login_attempt")
    op.drop_index(op.f("ix_login_attempt_source"), table_name="login_attempt")
    op.drop_index(op.f("ix_login_attempt_account"), table_name="login_attempt")
    op.drop_table("login_attempt")
    op.drop_table("dept")
    op.drop_index(op.f("ix_audit_event_created"), table_name="audit_event")
    op.drop_table("audit_event")
    op.drop_table("asset_info")
