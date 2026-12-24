"""One database per environment prefix. No credential-bearing connection strings."""

import os
import ssl
from pathlib import Path

from sqlalchemy import URL


class DatabaseConfigError(ValueError):
    """Safe operator-facing message without connection details."""


def settings(prefix="CCE_", *, sqlite_path=None):
    def env(name, default=None):
        return os.environ.get(prefix + name, default)

    pg = env("PG_HOST")
    mysql = env("MYSQL_HOST")
    options = {"hide_parameters": True}
    if sum(bool(value) for value in (pg, mysql, sqlite_path)) != 1:
        raise DatabaseConfigError("DB 종류를 하나만 지정하세요.")
    if pg:
        url = URL.create(
            "postgresql+psycopg",
            username=env("PG_USER", "cce"),
            password=os.environ[prefix + "PG_PASSWORD"],
            host=pg,
            port=int(env("PG_PORT", "5432")),
            database=env("PG_DATABASE", "cce"),
            query={"sslmode": env("PG_SSLMODE", "verify-full"), "connect_timeout": "5"},
        )
        options.update(pool_pre_ping=True, connect_args={"options": "-c timezone=UTC"})
    elif mysql:
        url = URL.create(
            "mysql+pymysql",
            username=env("MYSQL_USER", "cce"),
            password=os.environ[prefix + "MYSQL_PASSWORD"],
            host=mysql,
            port=int(env("MYSQL_PORT", "3306")),
            database=env("MYSQL_DATABASE", "cce"),
            query={"charset": "utf8mb4", "binary_prefix": "true"},
        )
        mode = env("MYSQL_SSLMODE", "verify-full")
        if mode == "verify-full":
            tls = {"ssl": ssl.create_default_context(cafile=env("MYSQL_CA") or None)}
        elif mode == "disable":
            tls = {"ssl_disabled": True}
        else:
            raise DatabaseConfigError("MySQL TLS 설정을 확인하세요.")
        options.update(
            pool_pre_ping=True,
            isolation_level="READ COMMITTED",
            connect_args={
                "connect_timeout": 5,
                "init_command": "SET SESSION time_zone='+00:00', default_storage_engine=InnoDB, sql_mode='STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION'",
                **tls,
            },
        )
    else:
        if not Path(sqlite_path).is_absolute():
            raise DatabaseConfigError("SQLite 절대 경로가 필요합니다.")
        url = URL.create("sqlite", database=str(sqlite_path))
    return url, options


def external_db():
    return bool(os.environ.get("CCE_PG_HOST") or os.environ.get("CCE_MYSQL_HOST"))
