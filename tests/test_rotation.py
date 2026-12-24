from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from CCE.models import (
    AuditEvent,
    Checklist,
    Finding,
    FindingEvent,
    UploadFile,
    UploadRecord,
    db,
)
from CCE.protection import protect_app


@pytest.fixture()
def legacy(app, tmp_path):
    before = app.config["REPORT_KEY"]
    path = tmp_path / "report_test.xml.enc"
    path.write_bytes(Fernet(before).encrypt(b"<report/>"))
    with app.app_context():
        db.session.get(UploadFile, 1).filename = path.name
        db.session.add(
            UploadRecord(
                upload_file_id=1,
                item_id="U-01",
                result="Weak",
                ip="",
                comment="note",
                data="detail",
            )
        )
        db.session.add(Checklist(platform="linux", name="Check", version="1"))
        db.session.flush()
        row = Finding(
            asset_id=1,
            checklist_id=1,
            item_id="U-01",
            last_weak=db.session.get(UploadFile, 1).upload_time,
        )
        db.session.add(
            FindingEvent(
                finding=row,
                action="request",
                actor="alice",
                note="조치",
                evidence="proof",
            )
        )
        db.session.commit()
    app.config.update(PREVIOUS_REPORT_KEY=before, REPORT_KEY=Fernet.generate_key())
    protect_app(app)
    return path


def rotate(app, apply=True):
    cmd = ["rotate-reports"]
    if apply:
        cmd.append("--apply")
    return app.test_cli_runner().invoke(args=cmd)


def test_dry_run_and_reencrypt_all_fields(app, legacy):
    old = legacy.read_bytes()
    assert "files=1 fields=4" in rotate(app, False).output
    assert legacy.read_bytes() == old
    result = rotate(app)
    assert result.exit_code == 0, result.output
    assert "files=0 fields=0" in rotate(app, False).output
    with pytest.raises(InvalidToken):
        Fernet(app.config["PREVIOUS_REPORT_KEY"]).decrypt(legacy.read_bytes())
    app.config["PREVIOUS_REPORT_KEY"] = None
    protect_app(app)
    assert rotate(app).exit_code != 0
    assert rotate(app, False).exit_code == 0
    assert app.extensions["reports"].decrypt(legacy.read_bytes()) == b"<report/>"
    with app.app_context():
        assert UploadRecord.query.one().comment == "note"
        assert UploadRecord.query.one().data == "detail"
        assert FindingEvent.query.one().note == "조치"
        assert FindingEvent.query.one().evidence == "proof"
        assert AuditEvent.query.filter_by(action="rotate_reports").count() == 1


def test_resume_after_database_failure(app, legacy):
    with patch.object(db.session, "commit", side_effect=SQLAlchemyError):
        assert rotate(app).exit_code != 0
    assert "files=0 fields=4" in rotate(app, False).output
    assert rotate(app).exit_code == 0
    assert "files=0 fields=0" in rotate(app, False).output


def test_preflight_corruption_or_missing_files(app, legacy):
    before = legacy.read_bytes()
    with app.app_context():
        db.session.execute(text("UPDATE upload_record SET data='invalid'"))
        db.session.commit()
    assert rotate(app).exit_code != 0
    assert legacy.read_bytes() == before
    legacy.rename(legacy.with_suffix(".bak"))
    assert "목록" in rotate(app).output


def test_refuse_key_reuse(app):
    app.config["MFA_KEY"] = app.config["REPORT_KEY"].decode()
    with pytest.raises(ValueError):
        protect_app(app)
