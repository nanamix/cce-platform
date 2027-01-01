"""Offline, resumable rotation. Keep both keys until a clean verification pass.

중단 후 재개할 수 있는 오프라인 키 교체 절차로, 검증에 성공할 때까지 두 키를 유지한다."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import click
from cryptography.fernet import InvalidToken
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import String, cast, select, update
from sqlalchemy.exc import SQLAlchemyError

from .database import write_lock
from .models import (
    AssetInfo,
    FindingEvent,
    IPAddress,
    PatchEvent,
    UploadFile,
    UploadRecord,
    db,
)
from .report_storage import report_store
from .retention import report_path
from .security import audit_event

COLUMNS = (
    (AssetInfo, "ip_address"),
    (AssetInfo, "hostname"),
    (UploadFile, "hostname"),
    (IPAddress, "ip"),
    (UploadRecord, "ip"),
    (UploadRecord, "comment"),
    (UploadRecord, "data"),
    (FindingEvent, "note"),
    (PatchEvent, "note"),
    (FindingEvent, "evidence"),
)


def pending(ciphertext):
    try:
        current_app.extensions["report_primary"].decrypt(ciphertext)
    except InvalidToken:
        # Distinguish a valid legacy value from corrupt or inaccessible data.
        # 유효한 이전 형식의 값과 손상되거나 접근할 수 없는 데이터를 구분한다.
        current_app.extensions["reports"].decrypt(ciphertext)
        return True
    return False


def replace_file(path, ciphertext):
    new = current_app.extensions["reports"].rotate(ciphertext)
    temporary = None
    try:
        with NamedTemporaryFile(
            dir=path.parent, prefix=".rotate-", delete=False
        ) as output:
            temporary = Path(output.name)
            output.write(new)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def rotate_files(apply):
    root = Path(current_app.config["UPLOAD_FOLDER"])
    if (
        root.is_symlink()
        or any(root.glob(".retention-*"))
        or any(root.glob(".rotate-*"))
    ):
        raise click.ClickException("업로드 경로와 미완료 정리·교체 파일을 확인하세요.")
    names = set(db.session.scalars(select(UploadFile.filename)))
    store = report_store()
    if names != (store.names() if store else {p.name for p in root.glob("*.xml.enc")}):
        raise click.ClickException("보고서 DB와 암호화 파일 목록이 일치하지 않습니다.")
    count = 0
    for name in sorted(names):
        if store:
            ciphertext, etag = store.read(name)
        else:
            path = report_path(root, name)
            ciphertext = path.read_bytes()
        if pending(ciphertext):
            count += 1
            if apply:
                if store:
                    store.write(
                        name,
                        current_app.extensions["reports"].rotate(ciphertext),
                        etag=etag,
                    )
                else:
                    replace_file(path, ciphertext)
    return count


def rotate_fields(apply):
    count = 0
    for model, name in COLUMNS:
        table = model.__table__
        column = table.c[name]
        # Page over ciphertext without triggering the ORM's transparent decryption.
        # ORM의 자동 복호화를 거치지 않고 암호문을 페이지 단위로 읽는다.
        after = None
        while True:
            query = select(table.c.id, cast(column, String)).where(column.is_not(None))
            if after is not None:
                query = query.where(table.c.id > after)
            rows = db.session.execute(query.order_by(table.c.id).limit(16)).all()
            if not rows:
                break
            for row_id, value in rows:
                ciphertext = value.encode("ascii")
                if pending(ciphertext):
                    count += 1
                    if apply:
                        # Binding through EncryptedText always uses the primary key.
                        # EncryptedText로 값을 바인딩할 때는 항상 주 암호화 키를 사용한다.
                        plain = (
                            current_app.extensions["reports"]
                            .decrypt(ciphertext)
                            .decode()
                        )
                        db.session.execute(
                            update(table)
                            .where(table.c.id == row_id)
                            .values({name: plain})
                        )
            after = rows[-1][0]
    return count


@click.command("rotate-reports")
@click.option("--apply", is_flag=True, help="백업과 쓰기 중지 후 실제 교체")
@with_appcontext
def rotate_reports(apply):
    if apply and not current_app.config.get("PREVIOUS_REPORT_KEY"):
        raise click.ClickException("교체에는 CCE_PREVIOUS_REPORT_KEY가 필요합니다.")
    try:
        if apply:
            write_lock()
        files = rotate_files(False)
        fields = rotate_fields(False)
        summary = f"files={files} fields={fields}"
        if not apply:
            click.echo("preview " + summary)
            return
        rotate_fields(True)
        rotate_files(True)
        if rotate_fields(False) or rotate_files(False):
            raise click.ClickException("교체 검증에 실패했습니다. 두 키를 유지하세요.")
        db.session.add(audit_event("rotate_reports", 200, summary))
        db.session.commit()
        click.echo("applied " + summary)
    except (InvalidToken, OSError, UnicodeError, SQLAlchemyError, ValueError) as exc:
        db.session.rollback()
        raise click.ClickException(
            "교체를 완료하지 못했습니다. 두 키를 유지하고 백업·DB·파일을 확인하세요."
        ) from exc
