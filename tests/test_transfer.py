from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

import click
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import URL, create_engine, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app import create_app
from CCE.db_config import settings
from CCE.models import (
    CVE,
    AdvisoryRelease,
    AgentSchedule,
    AssetInfo,
    AuditEvent,
    Checklist,
    CVEAlert,
    CVESync,
    Delivery,
    Finding,
    FindingEvent,
    InstalledRelease,
    MonthlyReport,
    PatchEvent,
    PatchIssue,
    PatchRequest,
    SLAPolicy,
    SSOIdentity,
    SSOTicket,
    UploadFile,
    UploadRecord,
    Users,
    db,
)
from CCE.schema import upgrade_database
from CCE.transfer import compare_rows, transfer

from .support import ASSET, HASH


@pytest.fixture
def original(tmp_path):
    report_key = Fernet.generate_key()
    mfa = Fernet.generate_key()
    folder = tmp_path / "uploads"
    app = create_app(
        {
            "TESTING": True,
            "REPORT_KEY": report_key,
            "MFA_KEY": mfa,
            "UPLOAD_FOLDER": str(folder),
            "SQLALCHEMY_DATABASE_URI": URL.create(
                "sqlite", database=str(tmp_path / "original.db")
            ),
        }
    )
    with app.app_context():
        upgrade_database()
        filename = "report_test.xml.enc"
        (folder / filename).write_bytes(Fernet(report_key).encrypt(b"<Report/>"))
        now = datetime.now(UTC).replace(tzinfo=None, microsecond=123456)
        db.session.add_all(
            [
                Users(
                    id="Case",
                    passwd=HASH,
                    lv=9,
                    otp_token=Fernet(mfa).encrypt(b"synthetic"),
                ),
                Users(id="case", passwd=HASH, lv=1),
                AssetInfo(id=8, **ASSET),
                SLAPolicy(
                    name="default", version=1, critical=0, high=2, medium=7, low=21
                ),
                MonthlyReport(
                    month="2024-02",
                    created=now,
                    summary='{"findings":{},"patches":{},"sla":{"unrated":[0,0,0],"critical":[0,0,0],"high":[0,0,0],"medium":[0,0,0],"low":[0,0,0]}}',
                ),
                CVE(
                    id="CVE-2026-00001",
                    published=now,
                    modified=now,
                    cvss="3.1",
                    score=75,
                    severity="high",
                    status="Analyzed",
                ),
                CVESync(id="nvd", since=now, through=now, completed=now),
                Checklist(id=12, platform="linux", name="기준 🛡", version="1"),
                SSOTicket(id="test", payload=b"pending", expires=now),
                Delivery(
                    day=date(2025, 2, 1),
                    channel="email",
                    state="sent",
                    attempts=1,
                    updated=now,
                ),
                AuditEvent(id=123, action="login", status=200, created=now),
            ]
        )
        db.session.flush()
        report = UploadFile(
            id=7,
            systems="linux",
            asset_id=8,
            checklist_id=12,
            filename=filename,
            reg_name="Case",
            controls_applied=True,
            checked_at=now,
        )
        finding = Finding(
            asset_id=8,
            checklist_id=12,
            item_id="U-01",
            last_weak=now,
            assignee="case",
            sla_due=now.date(),
        )
        db.session.add_all(
            [
                report,
                finding,
                InstalledRelease(asset_id=8, product="sample/demo@1.0"),
                AdvisoryRelease(
                    cve_id="CVE-2026-00001", product="sample/demo@1.0", revision=now
                ),
                PatchRequest(
                    id=17,
                    cve_id="CVE-2026-00001",
                    asset_id=8,
                    requester="Case",
                    active=True,
                    state="pending",
                    deferred_until=now.date(),
                    reviewed_revision=now,
                    updated=now,
                ),
                CVEAlert(
                    cve_id="CVE-2026-00001",
                    channel="email",
                    revision=now,
                    state="sent",
                    attempts=1,
                    updated=now,
                ),
                SSOIdentity(provider="google", identity="mapped", user_id="Case"),
                AgentSchedule(
                    asset_id=8,
                    checklist_id=12,
                    credential="digest",
                    hours=12,
                    started=now,
                    expires=now,
                ),
            ]
        )
        db.session.flush()
        db.session.add_all(
            [
                PatchIssue(
                    request_id=17,
                    provider="github",
                    destination="example/demo",
                    state="linked",
                    reference="33",
                    updated=now,
                ),
                PatchEvent(
                    request_id=17,
                    actor="Case",
                    action="request",
                    revision=now,
                    created=now,
                    note="패치 계획",
                ),
                UploadRecord(
                    upload_file_id=7,
                    item_id="U-01",
                    result="Weak",
                    comment="개인정보",
                    data="가" * 80000,
                    ip="192.0.2.1",
                ),
                FindingEvent(
                    finding=finding,
                    sla_due=now.date(),
                    action="request",
                    actor="case",
                    report_id=7,
                    note="메모",
                    evidence="A" * 65536,
                ),
            ]
        )
        db.session.commit()
        yield app
        db.session.remove()
        db.engine.dispose()


def destination(database, tmp_path):
    uri = database["SQLALCHEMY_DATABASE_URI"]
    if uri == "sqlite://":
        uri = URL.create("sqlite", database=str(tmp_path / "target.db"))
    return create_engine(uri, **database.get("SQLALCHEMY_ENGINE_OPTIONS", {}))


def test_roundtrip_preserves_ciphertext_ids_and_time(original, database, tmp_path):
    target = destination(database, tmp_path)
    output = tmp_path / "roundtrip.db"
    reverse = create_engine(URL.create("sqlite", database=str(output)))
    try:
        with db.engine.connect() as source:
            transfer(source, target, apply=True)
        with db.engine.connect() as source:
            transfer(source, target, verify=True)
        with target.begin() as conn:
            assert conn.scalar(select(func.count()).select_from(SSOTicket)) == 0
            assert conn.scalar(select(UploadFile.checked_at)).microsecond == 123456
            assert conn.scalar(select(UploadRecord.data)) == "가" * 80000
            assert conn.scalar(select(FindingEvent.evidence)) == "A" * 65536
            assert conn.scalar(select(Users.lv).where(Users.id == "case")) == 1
            assert conn.scalar(select(Users.lv).where(Users.id == "Case")) == 9
            inserted = conn.execute(
                AuditEvent.__table__.insert().values(action="after", status=200)
            )
            assert inserted.inserted_primary_key[0] > 123
        with target.connect() as source:
            transfer(source, reverse, apply=True)
        with db.engine.connect() as src, reverse.connect() as dst:
            for sql in [
                "SELECT data,comment FROM upload_record",
                "SELECT note,evidence FROM finding_event",
                "SELECT otp_token FROM user ORDER BY id",
                "SELECT credential FROM agent_schedule",
                "SELECT note FROM patch_event",
                "SELECT state FROM cve_alert",
                "SELECT identity FROM sso_identity",
            ]:
                assert src.execute(text(sql)).all() == dst.execute(text(sql)).all()
    finally:
        target.dispose()
        reverse.dispose()


def test_cli_preview_verify_and_protection(original, monkeypatch, tmp_path):
    runner = original.test_cli_runner()
    dest = tmp_path / "copy.db"
    monkeypatch.setenv("CCE_TARGET_SQLITE_PATH", str(dest))

    def invoke(*args):
        return runner.invoke(args=["db-copy", *args])

    assert "preview only" in invoke().output and not dest.exists()
    assert invoke("--verify").exit_code != 0 and not dest.exists()
    assert invoke("--apply", "--verify").exit_code != 0
    result = invoke("--apply")
    assert result.exit_code == 0, result.output
    assert dest.stat().st_mode & 0o077 == 0
    assert invoke("--verify").exit_code == 0
    assert invoke("--apply").exit_code != 0
    engine = create_engine(URL.create("sqlite", database=str(dest)))
    with engine.begin() as conn:
        conn.execute(text("UPDATE upload_record SET result='Good'"))
    assert invoke("--verify").exit_code != 0
    assert invoke("--apply").exit_code != 0
    assert db.session.scalar(select(UploadRecord.result)) == "Weak"
    engine.dispose()


def test_transaction_failure_rolls_back_data(original, database, tmp_path):
    target = destination(database, tmp_path)

    def interrupted(source, conn, table, expected, apply):
        compare_rows(source, conn, table, expected, apply)
        if table.name == "upload_record":
            raise SQLAlchemyError

    try:
        with (
            patch("CCE.transfer.compare_rows", side_effect=interrupted),
            db.engine.connect() as source,
            pytest.raises(SQLAlchemyError),
        ):
            transfer(source, target, apply=True)
        with target.connect() as conn:
            assert conn.scalar(select(func.count()).select_from(Users)) == 0
            assert conn.scalar(select(func.count()).select_from(UploadRecord)) == 0
        with db.engine.connect() as source:
            transfer(source, target, apply=True)
    finally:
        target.dispose()


def test_missing_files_and_same_db_blocked(original, monkeypatch, tmp_path):
    with db.engine.connect() as conn, pytest.raises(click.ClickException, match="분리"):
        transfer(conn, db.engine, apply=True)
    dest = tmp_path / "copy.db"
    monkeypatch.setenv("CCE_TARGET_SQLITE_PATH", str(dest))
    (Path(original.config["UPLOAD_FOLDER"]) / "report_test.xml.enc").rename(
        tmp_path / "detached"
    )
    assert original.test_cli_runner().invoke(args=["db-copy", "--apply"]).exit_code != 0
    assert not dest.exists()


def test_mysql_configuration(monkeypatch):
    monkeypatch.setenv("CCE_MYSQL_HOST", "db.example.invalid")
    monkeypatch.setenv("CCE_MYSQL_PASSWORD", Fernet.generate_key().decode())
    url, options = settings()
    assert url.drivername == "mysql+pymysql"
    assert options["connect_args"]["ssl"].check_hostname
    assert options["isolation_level"] == "READ COMMITTED"
    monkeypatch.setenv("CCE_PG_HOST", "other.invalid")
    with pytest.raises(ValueError):
        settings()


@pytest.mark.parametrize("key", ["reports", "mfa"])
def test_bad_key_does_not_create_target(original, monkeypatch, tmp_path, key):
    dest = tmp_path / "missing.db"
    monkeypatch.setenv("CCE_TARGET_SQLITE_PATH", str(dest))
    monkeypatch.setitem(original.extensions, key, Fernet(Fernet.generate_key()))
    result = original.test_cli_runner().invoke(args=["db-copy", "--apply"])
    assert result.exit_code != 0 and "InvalidToken" in result.output
    assert not dest.exists()


def test_reject_unsafe_targets(original, monkeypatch, tmp_path):
    runner = original.test_cli_runner()
    assert runner.invoke(args=["db-copy"]).exit_code != 0
    monkeypatch.setenv("CCE_TARGET_SQLITE_PATH", ":memory:")
    assert runner.invoke(args=["db-copy", "--apply"]).exit_code != 0
    dest = tmp_path / "public.db"
    dest.touch()
    dest.chmod(0o644)
    monkeypatch.setenv("CCE_TARGET_SQLITE_PATH", str(dest))
    assert runner.invoke(args=["db-copy", "--apply"]).exit_code != 0
    assert dest.stat().st_size == 0
    link = tmp_path / "link.db"
    link.symlink_to(tmp_path / "original.db")
    monkeypatch.setenv("CCE_TARGET_SQLITE_PATH", str(link))
    assert runner.invoke(args=["db-copy", "--apply"]).exit_code != 0


def test_reject_case_insensitive_collation():
    from unittest.mock import Mock

    from CCE.schema import check_collation

    conn = Mock()
    conn.dialect.name = "mysql"
    conn.scalar.return_value = "utf8mb4_general_ci"
    with pytest.raises(ValueError, match="대소문자"):
        check_collation(conn)


@pytest.fixture
def backups(tmp_path, monkeypatch):
    monkeypatch.setenv("CCE_BACKUP_KEY", Fernet.generate_key().decode())
    directory = tmp_path / "backups"
    directory.mkdir(mode=0o700)
    return directory


def test_backup_recovery_on_selected_database(original, database, backups, tmp_path):
    from CCE.backup import backup_key, create_backup

    target = destination(database, tmp_path)
    try:
        with db.engine.connect() as source:
            transfer(source, target, apply=True)
        with patch.object(type(db), "engine", target):
            create_backup(backups, backup_key())
    finally:
        target.dispose()
    (archive,) = backups.glob("*.ccebak")
    assert archive.stat().st_mode & 0o077 == 0
    assert b"SQLite format" not in archive.read_bytes()
    runner = original.test_cli_runner()
    verified = runner.invoke(args=["backup-verify", str(archive)])
    assert verified.exit_code == 0 and "files=1" in verified.output
    restored = tmp_path / "recovered"
    args = ["restore", str(archive), str(restored)]
    assert runner.invoke(args=args).exit_code == 0
    assert not restored.exists()
    result = runner.invoke(args=[*args, "--apply"])
    assert result.exit_code == 0, result.output
    assert runner.invoke(args=[*args, "--apply"]).exit_code != 0
    report = "report_test.xml.enc"
    assert (restored / "uploads" / report).read_bytes() == (
        tmp_path / "uploads" / report
    ).read_bytes()
    assert (restored / "uploads.db").stat().st_mode & 0o077 == 0
    recovered = create_engine(
        URL.create("sqlite", database=str(restored / "uploads.db"))
    )
    try:
        with db.engine.connect() as source:
            transfer(source, recovered, verify=True)
    finally:
        recovered.dispose()


def test_backup_tamper_and_wrong_keys(original, backups, tmp_path, monkeypatch):
    runner = original.test_cli_runner()
    assert runner.invoke(args=["backup", str(backups)]).exit_code == 0
    (archive,) = backups.glob("*.ccebak")
    data = archive.read_bytes()
    output = tmp_path / "restore"
    for damaged in [
        data[:-1],
        data[:52] + bytes([data[52] ^ 1]) + data[53:],
        b"bad",
        data + b"x",
    ]:
        archive.write_bytes(damaged)
        assert runner.invoke(args=["backup-verify", str(archive)]).exit_code != 0
        assert (
            runner.invoke(
                args=["restore", str(archive), str(output), "--apply"]
            ).exit_code
            != 0
        )
        assert not output.exists()
    archive.write_bytes(data)
    with monkeypatch.context() as context:
        context.setitem(original.extensions, "reports", Fernet(Fernet.generate_key()))
        assert runner.invoke(args=["backup-verify", str(archive)]).exit_code != 0
    monkeypatch.setenv("CCE_BACKUP_KEY", Fernet.generate_key().decode())
    assert runner.invoke(args=["backup-verify", str(archive)]).exit_code != 0
    assert (
        runner.invoke(args=["restore", str(archive), str(output), "--apply"]).exit_code
        != 0
    )
    assert not output.exists()


def test_no_partial_or_unsafe_backup(original, backups, monkeypatch):
    runner = original.test_cli_runner()
    args = ["backup", str(backups)]
    with patch("CCE.backup.unpack", side_effect=OSError):
        assert runner.invoke(args=args).exit_code != 0
    backups.chmod(0o755)
    assert runner.invoke(args=args).exit_code != 0
    backups.chmod(0o700)
    monkeypatch.setenv("CCE_BACKUP_KEY", original.config["REPORT_KEY"].decode())
    assert runner.invoke(args=args).exit_code != 0
    monkeypatch.delenv("CCE_BACKUP_KEY")
    assert runner.invoke(args=args).exit_code != 0
    assert not list(backups.iterdir())


def test_periodic_backup(original, backups):
    with patch("CCE.backup.time.sleep", side_effect=[None, KeyboardInterrupt]) as sleep:
        original.test_cli_runner().invoke(
            args=["backup", str(backups), "--every-hours", "12"]
        )
    assert sleep.call_count == 2
    sleep.assert_called_with(43200)
    files = list(backups.glob("*.ccebak"))
    assert len(files) == 2
    for path in files:
        assert (
            original.test_cli_runner()
            .invoke(args=["backup-verify", str(path)])
            .exit_code
            == 0
        )


def test_multi_block_archive_and_bad_entry(original, backups, tmp_path, monkeypatch):
    from io import BytesIO
    from zipfile import ZipFile

    from CCE.backup import backup_key, seal

    monkeypatch.setattr("CCE.backup.BLOCK", 4096)
    runner = original.test_cli_runner()
    assert runner.invoke(args=["backup", str(backups)]).exit_code == 0
    (archive,) = backups.glob("*.ccebak")
    assert runner.invoke(args=["backup-verify", str(archive)]).exit_code == 0
    stream = BytesIO()
    with ZipFile(stream, "w") as invalid:
        invalid.writestr("../unexpected.xml.enc", b"bad")
    with archive.open("wb") as output:
        seal(stream, output, backup_key())
    result = runner.invoke(
        args=["restore", str(archive), str(tmp_path / "output"), "--apply"]
    )
    assert result.exit_code != 0 and "안전하지 않은 파일명" in result.output
    assert not (tmp_path / "output").exists()
