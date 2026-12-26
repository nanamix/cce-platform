"""Portable encrypted snapshots, verified before publication and restore.

이식 가능한 암호화 스냅샷을 게시하거나 복원하기 전에 검증한다."""

import base64
import os
import shutil
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory, TemporaryFile
from uuid import uuid4
from zipfile import ZIP_STORED, BadZipFile, ZipFile

import click
from cryptography.exceptions import InvalidTag
from cryptography.fernet import InvalidToken
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import URL, create_engine
from sqlalchemy.exc import SQLAlchemyError

from .models import db
from .retention import report_path
from .transfer import check_source, raw_tables, require_source, transfer

MAGIC = b"CCEBACKUP01"
BLOCK = 1024 * 1024
DB_NAME = "uploads.db"


def backup_key():
    encoded = os.environ.get("CCE_BACKUP_KEY", "").encode()
    key = base64.b64decode(encoded, altchars=b"-_", validate=True)
    if len(key) != 32 or encoded != base64.urlsafe_b64encode(key):
        raise click.ClickException(
            "CCE_BACKUP_KEY에 별도의 32바이트 Base64 키가 필요합니다."
        )
    for name in (
        "SECRET_KEY",
        "REPORT_KEY",
        "PREVIOUS_REPORT_KEY",
        "MFA_KEY",
        "AUDIT_KEY",
        "METRICS_TOKEN",
    ):
        other = current_app.config.get(name)
        if isinstance(other, str):
            other = other.encode()
        if other in (encoded, key):
            raise click.ClickException("백업 키는 다른 키와 분리하세요.")
    return key


@contextmanager
def operation():
    try:
        yield backup_key()
    except (
        InvalidTag,
        InvalidToken,
        BadZipFile,
        SQLAlchemyError,
        OSError,
        ValueError,
        OverflowError,
    ) as exc:
        raise click.ClickException(
            f"백업 파일, DB, 경로 및 키를 확인하세요. ({type(exc).__name__})"
        ) from None


@contextmanager
def snapshot_db(path):
    engine = create_engine(
        URL.create("sqlite", database=str(path)), hide_parameters=True
    )
    try:
        yield engine
    finally:
        engine.dispose()


def snapshot(stream, work):
    require_source()
    path = work / DB_NAME
    with ZipFile(stream, "w") as archive:
        with snapshot_db(path) as target, db.engine.connect() as source:
            transfer(source, target, apply=True, save_report=archive.writestr)
        archive.write(path, DB_NAME)


def seal(source, output, key):
    nonce = os.urandom(12)
    encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(MAGIC)
    output.write(MAGIC + nonce)
    source.seek(0)
    while data := source.read(BLOCK):
        output.write(encryptor.update(data))
    output.write(encryptor.finalize())
    output.write(encryptor.tag)
    output.flush()
    os.fsync(output.fileno())


def unseal(source, output, key):
    if source.read(len(MAGIC)) != MAGIC:
        raise click.ClickException("지원하지 않는 백업 형식입니다.")
    nonce = source.read(12)
    start = source.tell()
    remaining = source.seek(0, os.SEEK_END) - start - 16
    if remaining <= 0:
        raise click.ClickException("백업 파일이 잘렸습니다.")
    source.seek(-16, os.SEEK_END)
    tag = source.read(16)
    source.seek(start)
    decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
    decryptor.authenticate_additional_data(MAGIC)
    while remaining:
        data = source.read(min(BLOCK, remaining))
        if not data:
            raise click.ClickException("백업 파일이 잘렸습니다.")
        output.write(decryptor.update(data))
        remaining -= len(data)
    # No ZIP or SQLite parser sees data before authentication succeeds.
    # 인증에 성공한 뒤에만 ZIP과 SQLite 파서에 데이터를 전달한다.
    output.write(decryptor.finalize())
    output.seek(0)


def unpack(path, key, work):
    if path.is_symlink() or not path.is_file():
        raise click.ClickException("일반 백업 파일을 지정하세요.")
    root = work / "uploads"
    root.mkdir(mode=0o700)
    database = work / DB_NAME
    with path.open("rb") as source, TemporaryFile(dir=work) as raw:
        unseal(source, raw, key)
        with ZipFile(raw) as archive:
            for entry in archive.infolist():
                name = entry.filename
                if entry.compress_type != ZIP_STORED or entry.orig_filename != name:
                    raise click.ClickException("백업 항목의 형식이 잘못되었습니다.")
                if name == DB_NAME:
                    destination = database
                elif name.endswith(".xml.enc"):
                    destination = report_path(root, name)
                else:
                    raise click.ClickException("백업에 알 수 없는 항목이 있습니다.")
                with archive.open(entry) as src, destination.open("xb") as dst:
                    destination.chmod(0o600)
                    shutil.copyfileobj(src, dst, BLOCK)
    if not database.is_file():
        raise click.ClickException("백업에 DB가 없습니다.")
    with snapshot_db(database) as engine, engine.connect() as conn:
        if (
            conn.exec_driver_sql("PRAGMA integrity_check").scalars().all() != ["ok"]
            or conn.exec_driver_sql("PRAGMA foreign_key_check").first()
        ):
            raise click.ClickException("복원 DB 무결성 검증 실패")
        counts = check_source(conn, raw_tables(), report_root=root)
        if counts["sso_ticket"]:
            raise click.ClickException("이전할 수 없는 SSO 요청입니다.")
    return f"rows={sum(counts.values())} files={counts['upload_file']}"


def private_directory(directory):
    if (
        not directory.is_absolute()
        or directory.is_symlink()
        or not directory.is_dir()
        or directory.stat().st_mode & 0o077
    ):
        raise click.ClickException("소유자 전용 디렉터리의 절대 경로가 필요합니다.")
    root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    if directory.resolve().is_relative_to(root):
        raise click.ClickException("업로드 경로 밖에 저장하세요.")


def create_backup(directory, key):
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    name = f"cce-{stamp}-{uuid4().hex}.ccebak"
    with NamedTemporaryFile(dir=directory, prefix=".pending-") as output:
        with TemporaryDirectory() as work, TemporaryFile(dir=work) as raw:
            snapshot(raw, Path(work))
            seal(raw, output, key)
        with TemporaryDirectory() as check:
            result = unpack(Path(output.name), key, Path(check))
        # Publish without overwriting another generation.
        # 기존 백업을 덮어쓰지 않고 새 백업을 게시한다.
        os.link(output.name, directory / name)
    click.echo(f"backup verified {result} file={name}")


@click.command("backup")
@click.argument("directory", type=click.Path(path_type=Path))
@click.option(
    "--every-hours",
    type=click.IntRange(1, 8760),
    help="즉시 백업한 뒤 지정한 시간 간격으로 반복합니다.",
)
@with_appcontext
def backup(directory, every_hours):
    with operation() as key:
        while True:
            private_directory(directory)
            create_backup(directory, key)
            if not every_hours:
                return
            time.sleep(every_hours * 3600)


@click.command("backup-verify")
@click.argument("archive", type=click.Path(path_type=Path))
@with_appcontext
def verify_backup(archive):
    with operation() as key, TemporaryDirectory() as work:
        result = unpack(archive, key, Path(work))
    click.echo(f"verified {result}")


@click.command("restore")
@click.argument("archive", type=click.Path(path_type=Path))
@click.argument("destination", type=click.Path(path_type=Path))
@click.option("--apply", is_flag=True, help="검증 후 새 데이터 디렉터리에 복원합니다.")
@with_appcontext
def restore(archive, destination, apply):
    with operation() as key:
        private_directory(destination.parent)
        if destination.exists() or destination.is_symlink():
            raise click.ClickException("새 복원 경로가 필요합니다.")
        with TemporaryDirectory(dir=destination.parent) as temp:
            work = Path(temp) / "data"
            work.mkdir(mode=0o700)
            result = unpack(archive, key, work)
            if apply:
                if destination.exists() or destination.is_symlink():
                    raise click.ClickException("복원 대상이 이미 있습니다.")
                work.rename(destination)
    click.echo(("restored " if apply else "preview only ") + result)
