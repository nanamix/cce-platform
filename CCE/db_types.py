"""Physical storage of the initial MySQL / MariaDB schema and its ORM models."""

import sqlalchemy as sa
from sqlalchemy.dialects import mysql

# Freeze these definitions for historical Alembic revisions.
STRING = sa.String().with_variant(sa.String(255), "mysql")
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
LONG_TEXT = sa.Text().with_variant(mysql.LONGTEXT(), "mysql")
