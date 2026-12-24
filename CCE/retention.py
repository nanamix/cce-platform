"""Operator-run cleanup. No scheduling and no deletion by default."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import mkdtemp

import click
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import delete, text

from .models import AuditEvent, IPAddress, LoginAttempt, UploadFile, UploadRecord, db
from .security import audit_event


def report_path(root, filename):
    if (
        not filename
        or Path(filename).name != filename
        or "\\" in filename
        or not filename.lower().endswith((".xml", ".xml.enc"))
    ):
        raise click.ClickException("안전하지 않은 파일명입니다. 원본을 확인하세요.")
    path = root / filename
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise click.ClickException("일반 파일만 정리할 수 있습니다.")
    return path


@click.command("retention")
@click.option(
    "--report-days", type=click.IntRange(1, 36500), default=90, show_default=True
)
@click.option(
    "--audit-days", type=click.IntRange(1, 36500), default=365, show_default=True
)
@click.option("--apply", is_flag=True, help="백업과 승인 후 실제 삭제합니다.")
@with_appcontext
def retention(report_days, audit_days, apply):
    now = datetime.now(UTC)
    root = Path(current_app.config["UPLOAD_FOLDER"])
    if root.is_symlink() or any(root.glob(".retention-*")):
        raise click.ClickException("저장 경로나 미완료 정리 디렉터리를 확인하세요.")
    if apply:
        db.session.execute(text("BEGIN IMMEDIATE"))
    reports = UploadFile.query.filter(
        UploadFile.upload_time < now - timedelta(days=report_days)
    )
    audit = AuditEvent.query.filter(
        AuditEvent.created < now - timedelta(days=audit_days)
    )
    attempts = LoginAttempt.query.filter(
        LoginAttempt.timestamp
        <= int(now.timestamp()) - current_app.config["LOGIN_WINDOW"]
    )
    expired = [(r.id, report_path(root, r.filename)) for r in reports]
    summary = (
        f"reports={len(expired)} audit={audit.count()} attempts={attempts.count()}"
    )
    click.echo(("apply " if apply else "preview ") + summary)
    if not apply:
        return
    # Quarantine on the same filesystem. Restore the files if the DB commit fails.
    moved = []
    quarantine = None
    try:
        for report_id, path in expired:
            if path.exists():
                if quarantine is None:
                    quarantine = Path(mkdtemp(dir=root, prefix=".retention-"))
                destination = quarantine / path.name
                path.rename(destination)
                moved.append((destination, path))
            for model in (UploadRecord, IPAddress):
                db.session.execute(
                    delete(model).where(model.upload_file_id == report_id)
                )
            db.session.execute(delete(UploadFile).where(UploadFile.id == report_id))
        audit.delete(synchronize_session=False)
        attempts.delete(synchronize_session=False)
        db.session.add(audit_event("retention", 200, summary))
        db.session.commit()
    except Exception:
        db.session.rollback()
        for saved, original in reversed(moved):
            saved.rename(original)
        if quarantine:
            quarantine.rmdir()
        raise
    for saved, _ in moved:
        saved.unlink()
    if quarantine:
        quarantine.rmdir()
