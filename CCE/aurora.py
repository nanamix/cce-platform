"""Explicit read-only preflight for a configured Amazon Aurora writer.

지정한 Amazon Aurora 쓰기 인스턴스를 읽기 전용으로 사전 점검한다."""

import click
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from .db_config import DatabaseConfigError, aurora_configured, guard_writer, settings
from .models import db
from .schema import check_collation


def probe(conn):
    check_collation(conn)
    if conn.dialect.name == "postgresql":
        secure = conn.exec_driver_sql(
            "SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()"
        ).scalar_one()
    else:
        secure = conn.exec_driver_sql("SHOW SESSION STATUS LIKE 'Ssl_cipher'").one()[1]
    if not secure:
        raise click.ClickException("Aurora TLS 연결을 확인하세요.")
    version = conn.exec_driver_sql("SELECT aurora_version()").scalar_one()
    if not version:
        raise click.ClickException("Aurora 엔진 버전을 확인할 수 없습니다.")
    return str(version)


@click.command("aurora-check")
@click.option(
    "--target", is_flag=True, help="이전 대상 CCE_TARGET_AURORA_* 설정을 점검합니다."
)
@with_appcontext
def check_aurora(target):
    prefix = "CCE_TARGET_" if target else current_app.config.get("ENV_PREFIX", "CCE_")
    if not aurora_configured(prefix):
        raise click.ClickException("Aurora 설정이 필요합니다.")
    engine = None
    try:
        if target:
            url, options = settings(prefix)
            engine = create_engine(url, **options)
            guard_writer(engine, prefix)
        else:
            engine = db.engine
        with engine.connect() as conn:
            version = probe(conn)
        click.echo(f"engine={engine.dialect.name} aurora={version} writer=ok tls=ok")
    except DatabaseConfigError as exc:
        raise click.ClickException(str(exc)) from None
    except (OSError, ValueError, SQLAlchemyError) as exc:
        raise click.ClickException(
            f"Aurora 연결과 엔진을 확인하세요. ({type(exc).__name__})"
        ) from None
    finally:
        if target and engine is not None:
            engine.dispose()
