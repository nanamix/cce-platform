from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from .models import db


def upgrade_database():
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "migrations")
    )
    with db.engine.begin() as connection:
        tables = set(inspect(connection).get_table_names())
        if tables and "alembic_version" not in tables:
            raise ValueError(
                "기존 CCE DB입니다. cce-platform 전용의 빈 데이터 경로를 사용하세요."
            )
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
