from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from flask import current_app
from sqlalchemy import inspect, select, text

from .db_config import DatabaseConfigError
from .models import TenantBinding, db

MIGRATIONS = str(Path(__file__).resolve().parents[1] / "migrations")


MYSQL_COLLATIONS = ("utf8mb4_0900_bin", "utf8mb4_nopad_bin")


def check_collation(connection):
    if connection.dialect.name == "mysql":
        collation = connection.scalar(text("SELECT @@collation_database"))
        if collation not in MYSQL_COLLATIONS:
            raise DatabaseConfigError(
                "대소문자와 공백을 구분하는 utf8mb4 데이터베이스가 필요합니다."
            )


@contextmanager
def migration_lock(connection):
    if connection.dialect.name == "postgresql":
        connection.execute(text("SELECT pg_advisory_xact_lock(442106,1)"))
    if connection.dialect.name != "mysql":
        yield
        return
    # DDL can commit implicitly. A transaction-level lock cannot cover upgrades.
    # DDL은 암묵적으로 커밋될 수 있어 트랜잭션 잠금만으로 전체 업그레이드를 보호할 수 없다.
    key = connection.scalar(text("SELECT LEFT(CONCAT('cce-', DATABASE()), 64)"))
    if connection.scalar(text("SELECT GET_LOCK(:key,10)"), {"key": key}) != 1:
        raise DatabaseConfigError("다른 DB 초기화 작업이 진행 중입니다.")
    try:
        check_collation(connection)
        yield
    finally:
        connection.execute(text("SELECT RELEASE_LOCK(:key)"), {"key": key})


def check_binding(connection, tables=None):
    scope = current_app.config.get("TENANT_ID")
    if tables is None:
        tables = inspect(connection).get_table_names()
    bound = None
    if "tenant_binding" in tables:
        bound = connection.execute(select(TenantBinding.tenant)).scalar_one_or_none()
    if bound != scope:
        raise DatabaseConfigError("DB의 조직·부서 소속이 일치하지 않습니다.")


def upgrade_database(engine=None):
    config = Config()
    config.set_main_option("script_location", MIGRATIONS)
    with (engine or db.engine).begin() as connection, migration_lock(connection):
        tables = set(inspect(connection).get_table_names())
        if tables and "alembic_version" not in tables:
            raise DatabaseConfigError(
                "기존 CCE DB입니다. cce-platform 전용의 빈 데이터 경로를 사용하세요."
            )
        if engine is None and tables:
            check_binding(connection, tables)
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        if engine is None and not tables and current_app.config.get("TENANT_ID"):
            connection.execute(
                TenantBinding.__table__.insert().values(
                    slot="scope", tenant=current_app.config["TENANT_ID"]
                )
            )
