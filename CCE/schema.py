from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from .models import db

MIGRATIONS = str(Path(__file__).resolve().parents[1] / "migrations")


def upgrade_database():
    config = Config()
    config.set_main_option("script_location", MIGRATIONS)
    with db.engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(442106,1)"))
        tables = set(inspect(connection).get_table_names())
        if tables and "alembic_version" not in tables:
            raise ValueError(
                "기존 CCE DB입니다. cce-platform 전용의 빈 데이터 경로를 사용하세요."
            )
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
