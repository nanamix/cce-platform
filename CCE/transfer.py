"""Offline database copy. Never change the source or replace existing rows.

원본을 변경하거나 기존 행을 덮어쓰지 않고 오프라인으로 DB를 복사한다."""

import os
from pathlib import Path

import click
from cryptography.fernet import InvalidToken
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import (
    MetaData,
    Text,
    create_engine,
    func,
    inspect,
    select,
    text,
    tuple_,
)
from sqlalchemy.exc import SQLAlchemyError

from .database import required_version
from .db_config import DatabaseConfigError, guard_writer, settings
from .models import db
from .protection import EncryptedText
from .report_storage import report_store
from .retention import report_path
from .schema import MYSQL_COLLATIONS, check_binding, check_collation, upgrade_database


def raw_tables():
    # Work with ciphertext verbatim, bypassing bind and result transformations.
    # 바인딩과 조회 결과 변환을 거치지 않고 암호문을 그대로 사용한다.
    meta = MetaData()
    for model in db.metadata.sorted_tables:
        table = model.to_metadata(meta)
        for column in table.columns:
            if isinstance(column.type, EncryptedText):
                column.type = Text()
    return meta.sorted_tables


def validate_schema(conn, tables):
    check_collation(conn)
    info = inspect(conn)
    names = set(info.get_table_names())
    if not names:
        return False
    if (
        names != {t.name for t in tables} | {"alembic_version"}
        or conn.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one_or_none()
        != required_version()
    ):
        raise click.ClickException("전용 DB와 최신 Alembic 버전을 확인하세요.")
    for table in tables:
        if {c["name"] for c in info.get_columns(table.name)} != set(table.c.keys()):
            raise click.ClickException("DB 열 구성이 다릅니다.")
    if conn.dialect.name == "mysql":
        engines = conn.execute(
            text(
                "SELECT ENGINE, TABLE_COLLATION FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME <> 'alembic_version'"
            )
        )
        if any(
            engine != "InnoDB" or collation not in MYSQL_COLLATIONS
            for engine, collation in engines
        ):
            raise click.ClickException("InnoDB와 DB 정렬 규칙을 확인하세요.")
    return True


def check_source(conn, tables, *, report_root=None, save_report=None):
    if not validate_schema(conn, tables):
        raise click.ClickException("원본 DB가 비어 있습니다.")
    check_binding(conn)
    # Restored archives must be verified independently of the live bucket.
    # 복원한 백업은 운영 버킷과 독립적으로 검증한다.
    store = report_store() if report_root is None else None
    root = report_root or Path(current_app.config["UPLOAD_FOLDER"])
    if (
        root.is_symlink()
        or any(root.glob(".retention-*"))
        or any(root.glob(".rotate-*"))
    ):
        raise click.ClickException("미완료 정리 또는 키 교체가 있습니다.")
    reports = current_app.extensions["reports"]
    files = set(conn.scalars(select(db.metadata.tables["upload_file"].c.filename)))
    if files != (store.names() if store else {p.name for p in root.glob("*.xml.enc")}):
        raise click.ClickException("보고서 파일과 DB 목록을 확인하세요.")
    for name in files:
        ciphertext = (
            store.read(name)[0] if store else report_path(root, name).read_bytes()
        )
        reports.decrypt(ciphertext)
        if save_report is not None:
            save_report(name, ciphertext)
    for table in tables:
        model = db.metadata.tables[table.name]
        for col in model.columns:
            if isinstance(col.type, EncryptedText):
                field = table.c[col.name]
                with conn.execute(
                    select(field)
                    .where(field.is_not(None))
                    .execution_options(yield_per=8)
                ) as rows:
                    for value in rows.scalars():
                        reports.decrypt(value.encode("ascii"))
    mfa = current_app.extensions.get("mfa")
    field = db.metadata.tables["user"].c.otp_token
    for value in conn.scalars(select(field).where(field.is_not(None))):
        if not mfa:
            raise click.ClickException("등록된 인증기를 확인할 MFA 키가 필요합니다.")
        mfa.decrypt(value)
    return {t.name: conn.scalar(select(func.count()).select_from(t)) for t in tables}


def check_target(conn, tables, verify):
    exists = validate_schema(conn, tables)
    if (
        verify
        and exists
        and conn.execute(
            select(1).select_from(db.metadata.tables["sso_ticket"]).limit(1)
        ).first()
    ):
        raise click.ClickException("대상 DB에 진행 중인 SSO 요청이 있습니다.")
    if verify and not exists:
        raise click.ClickException("검증할 대상 스키마가 없습니다.")
    if (
        exists
        and not verify
        and any(conn.execute(select(1).select_from(t).limit(1)).first() for t in tables)
    ):
        raise click.ClickException("대상에 데이터가 있어 중단했습니다.")
    return exists


def compare_rows(source, target, table, expected, apply):
    keys = list(table.primary_key.columns)
    pk = tuple_(*keys)
    count = 0
    batch_size = 8 if table.name in ("upload_record", "finding_event") else 128
    query = select(table).order_by(*keys).execution_options(yield_per=batch_size)
    with source.execute(query) as cursor:
        for rows in cursor.mappings().partitions(batch_size):
            if apply:
                target.execute(table.insert(), [dict(row) for row in rows])
            originals = {tuple(row[k.name] for k in keys): dict(row) for row in rows}
            copied = target.execute(
                select(table).where(pk.in_(list(originals)))
            ).mappings()
            actual = {tuple(row[k.name] for k in keys): dict(row) for row in copied}
            if originals != actual:
                raise click.ClickException(f"{table.name} 데이터 검증 실패")
            count += len(rows)
    if count != expected or count != target.scalar(
        select(func.count()).select_from(table)
    ):
        raise click.ClickException(f"{table.name} 행 수 검증 실패")


def transfer(source, target, *, apply=False, verify=False, save_report=None):
    if apply and verify:
        raise click.UsageError("--apply와 --verify는 각각 실행하세요.")
    tables = raw_tables()
    # Keep a single source snapshot for checks, row counts and copying.
    # 검사, 행 수 확인 및 복사에 같은 원본 스냅샷을 사용한다.
    if source.dialect.name == "sqlite":
        source.exec_driver_sql("BEGIN")
    elif source.dialect.name == "mysql":
        source.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        source.exec_driver_sql("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
    else:
        source.exec_driver_sql(
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
        )
    counts = check_source(source, tables, save_report=save_report)
    pending = counts.pop("sso_ticket")
    click.echo(
        f"tables={len(counts)} rows={sum(counts.values())} skipped_sso_tickets={pending}"
    )
    if source.engine.url == target.url:
        raise click.ClickException("원본과 대상을 분리하세요.")
    path = None
    if target.dialect.name == "sqlite":
        path = Path(target.url.database or "")
        if not path.is_absolute():
            raise click.ClickException("SQLite 대상 파일의 절대 경로가 필요합니다.")
    if path and path.is_symlink():
        raise click.ClickException("심볼릭 링크를 대상 DB로 사용할 수 없습니다.")
    if path and path.exists() and (not path.is_file() or path.stat().st_mode & 0o077):
        raise click.ClickException(
            "대상 SQLite 파일은 소유자만 접근할 수 있어야 합니다."
        )
    if path and not path.exists():
        if verify or not path.parent.is_dir():
            raise click.ClickException("대상 파일과 상위 경로를 확인하세요.")
        if not apply:
            return
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    with target.connect() as conn:
        ready = check_target(conn, tables, verify)
    if not apply and not verify:
        return
    if not ready:
        upgrade_database(target)
    with target.begin() as conn:
        if target.dialect.name == "sqlite":
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.exec_driver_sql("BEGIN IMMEDIATE" if apply else "BEGIN")
        check_target(conn, tables, verify)
        for table in tables:
            if table.name in counts:
                compare_rows(source, conn, table, counts[table.name], apply)
        if apply and target.dialect.name == "postgresql":
            for table in tables:
                if table.autoincrement_column is not None and counts.get(table.name):
                    last = conn.scalar(select(func.max(table.autoincrement_column)))
                    conn.execute(
                        text(
                            "SELECT setval(pg_get_serial_sequence(:name,'id'),:last,true)"
                        ),
                        {"name": table.name, "last": last},
                    )


def require_source():
    if (
        db.engine.dialect.name == "sqlite"
        and not Path(db.engine.url.database or "").is_file()
    ):
        raise click.ClickException("원본 SQLite 파일을 확인하세요.")


@click.command("db-copy")
@click.option("--apply", is_flag=True, help="빈 대상에 복사하고 커밋 전 대조합니다.")
@click.option(
    "--verify", is_flag=True, help="기존 대상과 원본을 읽기 전용으로 대조합니다."
)
@with_appcontext
def copy_database(apply, verify):
    target = None
    try:
        url, options = settings(
            "CCE_TARGET_", sqlite_path=os.environ.get("CCE_TARGET_SQLITE_PATH")
        )
        require_source()
        target = create_engine(url, **options)
        guard_writer(target, "CCE_TARGET_")
        with db.engine.connect() as source:
            transfer(source, target, apply=apply, verify=verify)
    except DatabaseConfigError as exc:
        raise click.ClickException(str(exc)) from None
    except (OSError, KeyError, ValueError, SQLAlchemyError, InvalidToken) as exc:
        raise click.ClickException(
            f"DB 연결, 스키마, 파일 또는 암호화 키를 확인하세요. ({type(exc).__name__})"
        ) from None
    finally:
        if target is not None:
            target.dispose()
    click.echo("copy verified" if apply else "verified" if verify else "preview only")
