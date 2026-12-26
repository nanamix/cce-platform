"""One database per environment prefix. No credential-bearing connection strings.

환경별 접두사마다 별도 DB를 사용하며 연결 문자열에 자격증명을 넣지 않는다."""

import os
import re
import ssl
from pathlib import Path

from sqlalchemy import URL, event
from sqlalchemy.exc import DisconnectionError

WRITER = re.compile(
    r"[a-z0-9-]+\.cluster-[a-z0-9]+\.[a-z0-9-]+\.rds\.amazonaws\.com(?:\.cn)?"
)


class DatabaseConfigError(ValueError):
    """Safe operator-facing message without connection details.

    연결 세부 정보를 제외한 운영자용 메시지."""


def aurora_configured(prefix):
    return any(key.startswith(prefix + "AURORA_") for key in os.environ)


def settings(prefix="CCE_", *, sqlite_path=None):
    pg = os.environ.get(prefix + "PG_HOST")
    mysql = os.environ.get(prefix + "MYSQL_HOST")
    aurora = aurora_configured(prefix)
    if sum(bool(value) for value in (pg, mysql, aurora, sqlite_path)) != 1:
        raise DatabaseConfigError("DB 종류를 하나만 지정하세요.")
    options = {"hide_parameters": True}
    if sqlite_path:
        if not Path(sqlite_path).is_absolute():
            raise DatabaseConfigError("SQLite 절대 경로가 필요합니다.")
        return URL.create("sqlite", database=str(sqlite_path)), options

    family = "AURORA" if aurora else "PG" if pg else "MYSQL"
    namespace = prefix + family + "_"

    def env(name, default=None):
        return os.environ.get(namespace + name, default)

    host = env("HOST", "")
    mode = env("SSLMODE", "verify-full")
    ca = env("CA") or None
    postgres = bool(pg)
    if aurora:
        engine = env("ENGINE", "").removeprefix("aurora-")
        if engine not in ("postgresql", "mysql"):
            raise DatabaseConfigError(
                "Aurora 엔진은 postgresql 또는 mysql을 지정하세요."
            )
        postgres = engine == "postgresql"
        if not WRITER.fullmatch(host):
            raise DatabaseConfigError(
                "Aurora 클러스터의 리전 Writer 엔드포인트가 필요합니다."
            )
        if (
            mode != "verify-full"
            or not ca
            or not Path(ca).is_absolute()
            or not Path(ca).is_file()
        ):
            raise DatabaseConfigError(
                "Aurora에는 verify-full과 RDS CA 번들 절대 경로가 필요합니다."
            )
        options["pool_recycle"] = 300

    if not env("PASSWORD"):
        raise DatabaseConfigError("전용 DB 암호가 필요합니다.")
    query = {"charset": "utf8mb4", "binary_prefix": "true"}
    options["pool_pre_ping"] = True
    if postgres:
        query = {"sslmode": mode, "connect_timeout": "5"}
        if ca:
            query["sslrootcert"] = ca
        if aurora:
            query.update(target_session_attrs="read-write", gssencmode="disable")
        options["connect_args"] = {"options": "-c timezone=UTC"}
    else:
        if mode == "verify-full":
            tls = {"ssl": ssl.create_default_context(cafile=ca)}
        elif mode == "disable":
            tls = {"ssl_disabled": True}
        else:
            raise DatabaseConfigError("MySQL TLS 설정을 확인하세요.")
        options.update(
            isolation_level="READ COMMITTED",
            connect_args={
                "connect_timeout": 5,
                "init_command": "SET SESSION time_zone='+00:00', default_storage_engine=InnoDB, sql_mode='STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION'",
                **tls,
            },
        )
    url = URL.create(
        "postgresql+psycopg" if postgres else "mysql+pymysql",
        username=env("USER", "cce"),
        password=env("PASSWORD"),
        host=host,
        port=int(env("PORT", "5432" if postgres else "3306")),
        database=env("DATABASE", "cce"),
        query=query,
    )
    return url, options


def guard_writer(engine, prefix="CCE_"):
    if not aurora_configured(prefix):
        return
    postgres = engine.dialect.name == "postgresql"

    @event.listens_for(engine, "checkout")
    def check_writer(connection, record, proxy):
        # A connection from before a failover can still respond to SELECT 1.
        # 장애 전환 이전의 연결도 SELECT 1에 응답할 수 있다.
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SHOW transaction_read_only"
                    if postgres
                    else "SELECT @@innodb_read_only"
                )
                read_only = cursor.fetchone()[0]
        finally:
            connection.rollback()
        if read_only != ("off" if postgres else 0):
            raise DisconnectionError("Aurora Writer 연결이 필요합니다.")


def external_db(prefix="CCE_"):
    return bool(
        os.environ.get(prefix + "PG_HOST")
        or os.environ.get(prefix + "MYSQL_HOST")
        or aurora_configured(prefix)
    )
