"""Physical storage of the initial MySQL / MariaDB schema and its ORM models.

초기 MySQL 및 MariaDB 스키마와 ORM 모델의 물리 저장 형식."""

import sqlalchemy as sa
from sqlalchemy.dialects import mysql

# Freeze these definitions for historical Alembic revisions.
# 과거 Alembic 리비전을 재현하기 위해 정의를 고정한다.
STRING = sa.String().with_variant(sa.String(255), "mysql")
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
LONG_TEXT = sa.Text().with_variant(mysql.LONGTEXT(), "mysql")
