"""Encrypt structured network identifiers with the report key."""

import sqlalchemy as sa
from alembic import op
from flask import current_app

from CCE.db_types import LONG_TEXT, STRING

revision = "0015"
down_revision = "0014"
FIELDS = [
    ("asset_info", "ip_address", sa.String(45), False),
    ("asset_info", "hostname", sa.String(253), True),
    ("upload_file", "hostname", sa.String(253), True),
    ("ip_address", "ip", STRING, False),
    ("upload_record", "ip", STRING, False),
]


def resize(encrypt):
    if op.get_bind().dialect.name == "sqlite":
        return  # SQLite does not enforce VARCHAR lengths.
    for table, field, original, nullable in FIELDS:
        op.alter_column(
            table,
            field,
            type_=LONG_TEXT if encrypt else original,
            existing_nullable=nullable,
        )


def convert(encrypt):
    conn = op.get_bind()
    for name, field, _, _ in FIELDS:
        table = sa.table(name, sa.column("id"), sa.column(field))
        column = table.c[field]
        base = (
            sa.select(table.c.id, column)
            .where(column.is_not(None))
            .order_by(table.c.id)
            .limit(256)
        )
        query = base
        while rows := conn.execute(query).all():
            cipher = current_app.extensions["reports"]
            changes = [
                {
                    "row_id": key,
                    "value": cipher.encrypt(value.encode()).decode()
                    if encrypt
                    else cipher.decrypt(value.encode()).decode(),
                }
                for key, value in rows
            ]
            conn.execute(
                table.update()
                .where(table.c.id == sa.bindparam("row_id"))
                .values({field: sa.bindparam("value")}),
                changes,
            )
            query = base.where(table.c.id > rows[-1][0])


def upgrade():
    conn = op.get_bind()
    indexes = {idx["name"] for idx in sa.inspect(conn).get_indexes("asset_info")}
    if "ix_asset_match" in indexes:
        op.drop_index("ix_asset_match", table_name="asset_info")
    if "ix_asset_platform" not in indexes:
        op.create_index("ix_asset_platform", "asset_info", ["platform"])
    resize(True)
    convert(True)


def downgrade():
    convert(False)
    resize(False)
    op.drop_index("ix_asset_platform", table_name="asset_info")
    op.create_index("ix_asset_match", "asset_info", ["platform", "ip_address"])
