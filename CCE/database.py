"""Serialize multi-row decisions with uploads, link changes and maintenance.

여러 행에 걸친 결정을 업로드, 연결 변경 및 유지보수와 순차 처리한다."""

from functools import cache

from alembic.script import ScriptDirectory
from sqlalchemy import text

from .models import db
from .schema import MIGRATIONS


def mysql_lock(conn):
    # The sole Alembic head row is stable and InnoDB releases it at transaction end.
    # Alembic의 단일 최신 버전 행은 고정되며 InnoDB가 트랜잭션 종료 시 잠금을 해제한다.
    conn.execute(
        text("SELECT version_num FROM alembic_version FOR UPDATE")
    ).scalar_one()


def write_lock():
    if db.engine.dialect.name == "sqlite":
        db.session.execute(text("BEGIN IMMEDIATE"))
    elif db.engine.dialect.name == "mysql":
        mysql_lock(db.session)
    else:
        db.session.execute(text("SELECT pg_advisory_xact_lock(442106,1)"))


@cache
def required_version():
    return ScriptDirectory(MIGRATIONS).get_current_head()


def check_ready():
    return (
        db.session.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one_or_none()
        == required_version()
    )
