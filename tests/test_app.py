import io
import secrets
from unittest.mock import patch
from zipfile import ZipFile

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.security import check_password_hash

from app import create_app
from CCE.models import AssetInfo, UploadFile, UploadRecord, Users, db
from CCE.schema import upgrade_database

from .support import ASSET, SAMPLE, login, token


def test_login_and_logout(client):
    assert client.post("/login").status_code == 400
    csrf = login(client)
    assert client.get("/logout").status_code == 405
    assert client.post("/logout").status_code == 400
    assert client.get("/").headers["Cache-Control"] == "no-store"
    assert client.post("/logout", data={"csrf_token": csrf}).location == "/login"
    assert client.get("/").location == "/login"


@pytest.mark.parametrize(
    "path",
    [
        "/asset_info",
        "/asset_info/edit/1",
        "/user_regi",
        "/xml_upload_content",
        "/download_content",
        "/download/linux.zip",
    ],
)
def test_requires_login(client, path):
    assert client.get(path).location == "/login"


def test_regular_user_permissions(client, app):
    csrf = login(client)
    assert "btn-user-register" not in client.get("/").text
    assert "private.xml" not in client.get("/records_content?keyword=linux").text
    assert client.get("/file_detail?file_id=1").status_code == 404
    for path in [
        "/asset_info",
        "/asset_info/edit/1",
        "/asset_info/delete/1",
        "/user_regi",
    ]:
        assert client.post(path, data={"csrf_token": csrf, **ASSET}).status_code == 403
    with app.app_context():
        assert db.session.get(AssetInfo, 1) is not None


def test_admin_registration_and_assets(client, app):
    csrf = login(client, "admin")
    assert "private.xml" in client.get("/records_content").text
    form = {"csrf_token": csrf, "id": "bob", "passwd": SAMPLE, "lv": "1"}
    assert client.post("/user_regi", data={**form, "lv": "42"}).status_code == 400
    assert (
        client.post("/user_regi", data={**form, "passwd": SAMPLE[:4]}).status_code
        == 400
    )
    assert client.post("/user_regi", data=form).status_code == 200
    with app.app_context():
        assert check_password_hash(db.session.get(Users, "bob").passwd, SAMPLE)
    data = {**ASSET, "csrf_token": csrf}
    assert (
        client.post("/asset_info", data={**data, "ip_address": "invalid"}).status_code
        == 400
    )
    assert client.post("/asset_info", data=data).status_code == 302
    edit = client.get(
        "/asset_info/edit/1", headers={"X-Requested-With": "XMLHttpRequest"}
    )
    assert edit.text.count('id="asset-form"') == 1
    assert (
        client.post("/asset_info/edit/1", data={**data, "memo": "edited"}).status_code
        == 302
    )
    assert "edited" in client.get("/asset_info").text
    assert (
        client.post("/asset_info/delete/1", data={"csrf_token": csrf}).status_code
        == 302
    )
    with app.app_context():
        assert db.session.get(AssetInfo, 1) is None


def test_session_rechecks_user(app, client):
    login(client, "admin")
    with app.app_context():
        admin = db.session.get(Users, "admin")
        admin.lv = 1
        db.session.commit()
    assert client.get("/user_regi").status_code == 403
    with app.app_context():
        db.session.delete(db.session.get(Users, "admin"))
        db.session.commit()
    assert client.get("/").location == "/login"


def upload(client, csrf, xml, system="linux"):
    return client.post(
        "/upload_ajax",
        data={
            "csrf_token": csrf,
            "system": system,
            "xml_file": (io.BytesIO(xml), "report.xml"),
        },
    )


@pytest.mark.parametrize(
    ("system", "tag", "attr", "item"),
    [
        ("linux", "Code", "id", "U-01"),
        ("nginx", "Code", "id", "WM-01"),
        ("apache", "Code", "id", "AP-01"),
        ("db", "CODE", "id", "DY-01"),
        ("windows", "Code", "Id", "PC-01"),
        ("docker", "CODE", "Id", "DK-01"),
        ("k8s", "CODE", "Id", "KM-01"),
        ("k8s", "CODE", "Id", "KW-01"),
    ],
)
def test_upload_formats(client, app, tmp_path, system, tag, attr, item):
    csrf = login(client)
    index = "K8S-WORKER" if item.startswith("KW") else "K8S-MASTER"
    ip = (
        "<ipAddress>inet 192.0.2.8/24</ipAddress>"
        if system in {"linux", "nginx", "apache"}
        else "<IPAddress>192.0.2.8</IPAddress>"
    )
    xml = f'<report>{ip}<index>{index}</index><{tag} {attr}="{item}"><Result>Good</Result><DATA>&lt;example&gt;</DATA></{tag}></report>'.encode()
    preview = client.post(
        "/upload_ajax",
        data={
            "csrf_token": csrf,
            "system": system,
            "operation": "preview",
            "xml_file": (io.BytesIO(xml), "preview.xml"),
        },
    )
    assert preview.status_code == 200 and item.split("-")[0] + "-v1" in preview.text
    result = upload(client, csrf, xml, system)
    assert result.status_code == 200 and "&lt;example&gt;" in result.text
    with app.app_context():
        saved = UploadFile.query.filter_by(reg_name="alice").one()
        payload = (tmp_path / saved.filename).read_bytes()
        assert payload != xml
        assert app.extensions["reports"].decrypt(payload) == xml
        assert UploadRecord.query.one().reg_name == "alice"
        file_id = saved.id
    assert item in client.get(f"/file_detail?file_id={file_id}").text
    login(client, "admin")
    assert "192.0.2.8" in client.get(f"/file_detail?file_id={file_id}").text


@pytest.mark.parametrize(
    "xml",
    [
        b"<broken",
        b"<report/>",
        b"<!DOCTYPE report><report/>",
        b'<report><Code id="U-01"/></report>',
        b'<report><ipAddress>inet 192.0.2.1</ipAddress><Code id="U-01extra"/></report>',
    ],
)
def test_invalid_upload_is_not_persisted(client, app, tmp_path, xml):
    assert upload(client, login(client), xml).status_code == 400
    with app.app_context():
        assert UploadFile.query.count() == 1 and UploadRecord.query.count() == 0
    assert not list(tmp_path.iterdir())


def test_upload_rollback(client, app, tmp_path):
    csrf = login(client)
    xml = b'<report><ipAddress>inet 192.0.2.1</ipAddress><Code id="U-01"/></report>'
    with patch.object(
        db.session, "commit", side_effect=SQLAlchemyError("internal detail")
    ):
        response = upload(client, csrf, xml)
    assert response.status_code == 500 and "internal detail" not in response.text
    assert not list(tmp_path.iterdir())
    with app.app_context():
        assert UploadFile.query.count() == 1 and UploadRecord.query.count() == 0


def test_initialize_creates_only_admin_and_does_not_overwrite(client, app):
    from init_db import initialize

    with app.app_context():
        db.drop_all()
        db.session.execute(text("DROP TABLE alembic_version"))
        db.session.commit()
        with patch("init_db.getpass", return_value=SAMPLE) as prompt:
            initialize()
            initialize()
        assert prompt.call_count == 2
        admin = Users.query.one()
        assert admin.id == "admin" and admin.lv == 9
        assert admin.lastlogin is None
        assert check_password_hash(admin.passwd, SAMPLE)
    login(client, "admin")


def test_reset_requires_existing_user_and_revokes_session(app, client):
    from init_db import initialize

    login(client)
    with app.app_context():
        with pytest.raises(ValueError):
            initialize("missing")
        with patch("init_db.getpass", return_value=secrets.token_urlsafe(20)):
            initialize("alice")
        assert db.session.get(Users, "alice").lv == 1
    assert client.get("/").location == "/login"


def test_legacy_credentials_rejected(app, client):
    with app.app_context():
        db.session.get(Users, "alice").passwd = SAMPLE
        db.session.commit()
    response = client.post(
        "/login",
        data={
            "username": "alice",
            "password": SAMPLE,
            "csrf_token": token(client.get("/login")),
        },
    )
    assert response.status_code == 200
    assert client.get("/").location == "/login"


def test_request_limits_and_csrf(client, app, tmp_path):
    csrf = login(client, "admin")
    for path in [
        "/asset_info",
        "/asset_info/edit/1",
        "/asset_info/delete/1",
        "/user_regi",
        "/upload_ajax",
    ]:
        assert client.post(path).status_code == 400
    app.config["MAX_CONTENT_LENGTH"] = 1024
    assert upload(client, csrf, b" " * 2048).status_code == 413
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("tag,attr", [("CODE", "Id"), ("Code", "Id")])
def test_mariadb_versions(client, tag, attr):
    xml = f'<report><IPAddress>192.0.2.8</IPAddress><{tag} {attr}="DY-01"/></report>'
    assert upload(client, login(client), xml.encode(), "db").status_code == 200


def test_apache_without_ip_and_duplicate_filename(client, tmp_path):
    csrf = login(client)
    xml = b'<report><Code id="AP-01"/></report>'
    for _ in range(2):
        assert upload(client, csrf, xml, "apache").status_code == 200
    assert len(list(tmp_path.glob("*.xml.enc"))) == 2


@pytest.fixture()
def archives(app, tmp_path, monkeypatch):
    from hashlib import sha256

    from CCE.downloads import RELEASES

    app.config["DOWNLOAD_DIR"] = str(tmp_path)
    for name, (label, _, note) in RELEASES.items():
        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("sample.txt", name)
        payload = buffer.getvalue()
        (tmp_path / name).write_bytes(payload)
        monkeypatch.setitem(RELEASES, name, (label, sha256(payload).hexdigest(), note))


def test_download_allowlist(client, archives):
    login(client)
    assert client.get("/download/unknown.zip").status_code == 404
    with client.get("/download/nginx.zip") as response:
        assert response.status_code == 200
        assert response.headers["Content-Disposition"].startswith("attachment")


def test_dtd_and_depth_limits():
    from CCE.upload_processors import InvalidReportError, parse_report

    xml = b'<report><Code id="AP-01"/></report>'
    for document in (b"<!DOCTYPE report>" + xml, b"<a>" * 65 + xml + b"</a>" * 65):
        with pytest.raises(InvalidReportError):
            parse_report(io.BytesIO(document), "apache")


def test_login_budget_and_expiry(app, client):
    app.config.update(LOGIN_ACCOUNT_LIMIT=2, LOGIN_IP_LIMIT=3, LOGIN_WINDOW=60)

    def attempt(name, forwarded):
        return client.post(
            "/login",
            data={"username": name, "password": SAMPLE[:3], "csrf_token": csrf},
            headers={"X-Forwarded-For": forwarded},
        )

    with patch("CCE.security.time.time", return_value=1900000000):
        csrf = token(client.get("/login"))
        assert attempt("alice", "192.0.2.1").status_code == 200
        assert attempt("alice", "192.0.2.2").status_code == 200
        limited = attempt("alice", "192.0.2.3")
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) == 60
        assert attempt("admin", "192.0.2.4").status_code == 200
        assert attempt("other", "192.0.2.5").status_code == 429
    with patch("CCE.security.time.time", return_value=1900000061):
        assert attempt("alice", "192.0.2.6").status_code == 200


def test_login_success_releases_reservation(app, client):
    app.config.update(LOGIN_ACCOUNT_LIMIT=1, LOGIN_IP_LIMIT=1)
    login(client)
    login(client)


def test_audit_privacy_and_denial(app, client):
    from CCE.models import AuditEvent

    csrf = login(client)
    client.get("/file_detail?file_id=1&keyword=private")
    client.post("/user_regi", data={"csrf_token": csrf})
    client.post("/logout", data={"csrf_token": csrf})
    with app.app_context():
        events = AuditEvent.query.all()
        assert [(e.action, e.status) for e in events] == [
            ("login", 302),
            ("file_detail", 404),
            ("user_regi", 403),
            ("logout", 302),
        ]
        assert len({e.actor for e in events}) == 1
        for e in events:
            for raw in [SAMPLE, csrf, "alice", "127.0.0.1", "private"]:
                assert raw not in repr(vars(e))


def test_quarantined_downloads(client):
    login(client)
    for name in ["linux.zip", "maria.zip", "docker.zip"]:
        assert client.get("/download/" + name).status_code == 403
        assert "/download/" + name not in client.get("/download_content").text


def test_archive_integrity_and_download_page(client, archives):
    from CCE.downloads import RELEASES

    login(client)
    page = client.get("/download_content")
    for name in RELEASES:
        assert "/download/" + name in page.text
        with client.get("/download/" + name) as result:
            assert result.status_code == 200
    with patch.dict(RELEASES, {"nginx.zip": ("Nginx", "0" * 64, "")}):
        assert client.get("/download/nginx.zip").status_code == 503


def test_retention_preview_rollback_and_apply(app, tmp_path):
    from datetime import UTC, datetime, timedelta

    from CCE.models import AuditEvent, IPAddress

    old = datetime.now(UTC) - timedelta(days=400)
    path = tmp_path / "past.xml"
    path.write_bytes(b"<report/>")
    with app.app_context():
        past = UploadFile(
            filename=path.name,
            upload_time=old,
            ip_addresses=[IPAddress(ip="192.0.2.9")],
        )
        db.session.add(past)
        db.session.flush()
        db.session.add(
            UploadRecord(
                upload_file_id=past.id, item_id="U-01", ip="192.0.2.9", result="Good"
            )
        )
        db.session.add(AuditEvent(action="old", status=200, created=old))
        db.session.commit()
    runner = app.test_cli_runner()
    preview = runner.invoke(args=["retention"])
    assert preview.exit_code == 0 and "preview reports=1 audit=1" in preview.output
    assert path.exists()
    with patch.object(db.session, "commit", side_effect=SQLAlchemyError("rollback")):
        result = runner.invoke(args=["retention", "--apply"])
    assert result.exit_code and path.exists()
    with app.app_context():
        assert UploadFile.query.count() == 2 and UploadRecord.query.count() == 1
    result = runner.invoke(args=["retention", "--apply"])
    assert result.exit_code == 0 and not path.exists()
    with app.app_context():
        assert UploadFile.query.one().filename == "private.xml"
        assert AuditEvent.query.one().action == "retention"
        assert UploadRecord.query.count() == IPAddress.query.count() == 0


def test_retention_rejects_symlinks(app, tmp_path):
    from datetime import UTC, datetime, timedelta

    path = tmp_path / "preserve.xml"
    path.touch()
    (tmp_path / "private.xml").symlink_to(path)
    with app.app_context():
        UploadFile.query.one().upload_time = datetime.now(UTC) - timedelta(days=100)
        db.session.commit()
    assert app.test_cli_runner().invoke(args=["retention", "--apply"]).exit_code != 0
    assert path.exists()
    with app.app_context():
        assert UploadFile.query.count() == 1


def test_production_settings(monkeypatch, tmp_path):
    from wsgi import production_app

    monkeypatch.delenv("CCE_SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError):
        production_app()
    monkeypatch.setenv("CCE_SECRET_KEY", secrets.token_hex(32))
    monkeypatch.setenv("CCE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("CCE_MFA_KEY", raising=False)
    with pytest.raises(RuntimeError, match="CCE_MFA_KEY"):
        production_app()
    monkeypatch.setenv("CCE_MFA_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("CCE_HOST", "localhost")
    monkeypatch.setenv("CCE_REPORT_KEY", Fernet.generate_key().decode())
    (tmp_path / "uploads.db").touch()
    app = production_app()
    assert app.config["REQUIRE_MFA"]
    with app.app_context():
        upgrade_database()
    client = app.test_client()
    assert (
        client.get("/login", headers={"X-Forwarded-Proto": "https"}).status_code == 400
    )
    assert client.get("/login", base_url="https://other.invalid").status_code == 400
    response = client.get("/login", base_url="https://localhost")
    assert response.status_code == 200
    assert response.headers["Referrer-Policy"] == "same-origin"
    assert "Secure" in response.headers["Set-Cookie"]
    assert "max-age=" in response.headers["Strict-Transport-Security"]
    probe = "https://192.0.2.10:8443"
    assert client.get("/healthz", base_url=probe).status_code == 400
    monkeypatch.setenv("CCE_ALB_HEALTH", "1")
    behind_alb = production_app()
    proxy = behind_alb.test_client()
    assert proxy.get("/healthz", base_url=probe).status_code == 200
    for url, path in [
        (probe, "/login"),
        ("https://other.invalid:8443", "/healthz"),
        ("https://192.0.2.10:443", "/healthz"),
        ("http://192.0.2.10:8443", "/healthz"),
    ]:
        assert proxy.get(path, base_url=url).status_code == 400
    with behind_alb.app_context():
        db.engine.dispose()
    with app.app_context():
        db.engine.dispose()


def test_index_data_guard():
    from scripts.check_git_data import classify

    for path in (
        "instance/other",
        "reports/a.XML",
        ".env.local",
        "uploads.db-wal",
        "server.key",
        "cache.pyc",
        "test.sqlite3",
        "private/snapshot.ccebak",
    ):
        assert classify(path)
    assert classify(".env.example") is None
    assert classify("CCE/models.py") is None


def test_user_changes_and_upload_have_audit_evidence(app, client):
    from CCE.models import AuditEvent

    csrf = login(client, "admin")
    client.post("/asset_info", data={**ASSET, "csrf_token": csrf})
    result = upload(client, csrf, b'<report><Code id="AP-01"/></report>', "apache")
    assert result.status_code == 200
    with app.app_context():
        events = AuditEvent.query.order_by(AuditEvent.id).all()
        assert [e.action for e in events] == ["login", "asset_info", "upload_ajax"]
        assert all(e.target and e.target.isdecimal() for e in events[1:])


def test_existing_db_setup_preserves_reports_and_accounts(app, client):
    from CCE.models import AuditEvent, LoginAttempt
    from init_db import initialize

    with app.app_context():
        upgrade_database()
        with patch("init_db.getpass") as prompt:
            initialize()
            prompt.assert_not_called()
        assert UploadFile.query.one().filename == "private.xml"
        assert Users.query.count() == 2
    login(client, "admin")
    with app.app_context():
        assert AuditEvent.query.one().action == "login"
        assert LoginAttempt.query.count() == 0


def test_protected_export(app, client, tmp_path):
    from CCE.models import AuditEvent

    csrf = login(client)
    marker = secrets.token_hex(16)
    xml = f'<report><ipAddress>inet 192.0.2.1</ipAddress><Code id="U-01"><Comment>api_key={marker}</Comment><DATA>=sample</DATA></Code></report>'.encode()
    uploaded = upload(client, csrf, xml)
    assert uploaded.status_code == 200 and marker not in uploaded.text
    with app.app_context():
        report = UploadFile.query.filter_by(reg_name="alice").one()
        assert report.asset_id == 1 and report.match_status == "auto"
        assert report.profile == "U-v1"
        payload = (tmp_path / report.filename).read_bytes()
        assert (
            app.extensions["reports"].decrypt(payload) == xml
            and marker.encode() not in payload
        )
        raw = db.session.execute(text("SELECT comment, data FROM upload_record")).one()
        assert all(marker not in field and "sample" not in field for field in raw)
        path = f"/reports/{report.id}/csv"
    assert client.post(path).status_code == 400
    assert client.post("/reports/1/csv", data={"csrf_token": csrf}).status_code == 404
    result = client.post(path, data={"csrf_token": csrf})
    assert result.status_code == 200 and "'=sample" in result.text
    assert marker not in result.text and "비공개" in result.text
    with app.app_context():
        assert AuditEvent.query.filter_by(action="export_csv", status=200).count() == 1


@pytest.mark.parametrize(
    ("host", "expected"),
    [("host.local", "auto"), ("other.local", "conflict"), ("", "auto")],
)
def test_hostname_agreement(app, client, host, expected):
    with app.app_context():
        db.session.get(AssetInfo, 1).hostname = "host.local"
        db.session.commit()
    xml = f'<report><HostName>{host}</HostName><ipAddress>inet 192.0.2.1</ipAddress><Code id="U-01"/></report>'.encode()
    assert upload(client, login(client), xml).status_code == 200
    with app.app_context():
        row = UploadFile.query.filter_by(reg_name="alice").one()
        assert row.match_status == expected
        assert row.asset_id == (1 if expected == "auto" else None)


def test_ambiguous_and_manual_link(client, app):
    with app.app_context():
        db.session.add(AssetInfo(**ASSET))
        db.session.add(AssetInfo(**{**ASSET, "platform": "db"}))
        db.session.commit()
    csrf = login(client)
    xml = b'<report><ipAddress>inet 192.0.2.1</ipAddress><Code id="U-01"/></report>'
    assert upload(client, csrf, xml).status_code == 200
    with app.app_context():
        report = UploadFile.query.filter_by(reg_name="alice").one()
        assert report.match_status == "ambiguous" and report.asset_id is None
        path = f"/reports/{report.id}/asset"
    assert (
        client.post(path, data={"csrf_token": csrf, "asset_id": 1}).status_code == 403
    )
    assert client.get("/records_content?asset_id=1").status_code == 403
    csrf = login(client, "admin")
    assert (
        client.post(path, data={"csrf_token": csrf, "asset_id": 3}).status_code == 400
    )
    assert (
        client.post(path, data={"csrf_token": csrf, "asset_id": 1}).status_code == 302
    )
    listing = client.get("/records_content?asset_id=1")
    assert "관리자 확인" in listing.text and "private.xml" not in listing.text
    assert (
        client.post("/asset_info/delete/1", data={"csrf_token": csrf}).status_code
        == 409
    )
    assert (
        client.post(path, data={"csrf_token": csrf, "asset_id": 0}).status_code == 302
    )
    assert (
        client.post("/asset_info/delete/1", data={"csrf_token": csrf}).status_code
        == 302
    )


def test_checklist_version_and_platform(client, app):
    csrf = login(client, "admin")
    for version in ("2026.1", "2026.2"):
        form = {
            "csrf_token": csrf,
            "platform": "linux",
            "name": "Internal",
            "version": version,
        }
        assert client.post("/checklists", data=form).status_code == 302
    assert client.post("/checklists", data=form).status_code == 409
    csrf = login(client)
    assert client.get("/checklists").status_code == 403
    assert "Internal" in client.get("/xml_upload_content").text
    form = {"csrf_token": csrf, "system": "db", "checklist_id": "1"}
    assert client.post("/upload_ajax", data=form).status_code == 400
    xml = b'<report><ipAddress>inet 192.0.2.1</ipAddress><Code id="U-01"/></report>'
    response = client.post(
        "/upload_ajax",
        data={**form, "system": "linux", "xml_file": (io.BytesIO(xml), "test.xml")},
    )
    assert "Internal 2026.1" in response.text and "2026.2" not in response.text


def test_rejects_legacy_database(tmp_path):
    app = create_app(
        {
            "REPORT_KEY": Fernet.generate_key(),
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "UPLOAD_FOLDER": str(tmp_path),
        }
    )
    with app.app_context():
        with db.engine.begin() as con:
            con.execute(text("CREATE TABLE legacy (id INTEGER)"))
        with pytest.raises(ValueError, match="기존 CCE"):
            upgrade_database()
        db.engine.dispose()


def test_no_report_key_fallback(tmp_path):
    with pytest.raises(ValueError, match="CCE_REPORT_KEY"):
        create_app({"REPORT_KEY": None, "UPLOAD_FOLDER": str(tmp_path)})


def test_migrations_match_models(app):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    with app.app_context(), db.engine.connect() as conn:
        if conn.dialect.name == "sqlite":
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert compare_metadata(MigrationContext.configure(conn), db.metadata) == []


def test_database_enforces_references(app):
    with app.app_context():
        db.session.add(UploadFile(filename="orphan.xml.enc", asset_id=123456))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_archive_states(client, archives, tmp_path):
    login(client)
    path = tmp_path / "nginx.zip"
    path.unlink()
    for status in ("미설치", "무결성 오류"):
        page = client.get("/download_content").text
        assert status in page and "배포 보류" in page
        assert "/download/nginx.zip" not in page
        assert "/download/pc.zip" in page
        assert client.get("/download/nginx.zip").status_code == 503
        path.write_bytes(b"invalid")


@pytest.mark.parametrize("entry", ["../escape", "C:/absolute", "empty", "corrupt"])
def test_invalid_zip_structure(entry):
    from CCE.downloads import valid_archive

    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        if entry != "empty":
            archive.writestr(entry, b"sample-data")
    payload = buffer.getvalue()
    if entry == "corrupt":
        payload = payload.replace(b"sample-data", b"broken-data")
    assert not valid_archive(payload)


def test_archive_recheck(client, archives, tmp_path):
    from CCE.downloads import MAX_ARCHIVE

    login(client)
    path = tmp_path / "nginx.zip"
    original = path.read_bytes()
    path.write_bytes(b"x" * (MAX_ARCHIVE + 1))
    page = client.get("/download_content").text
    assert "크기 초과" in page and "오류 1종" in page
    assert "파일 다시 검사" in page and "/download/nginx.zip" not in page
    path.write_bytes(original)
    page = client.get("/download_content").text
    assert "오류 0종" in page and "/download/nginx.zip" in page
    path.write_bytes(b"changed")
    assert client.get("/download/nginx.zip").status_code == 503


def test_collector_history_matches_catalog():
    from CCE.downloads import RELEASES, catalog_history

    for name, (_, digest, _) in RELEASES.items():
        assert catalog_history(name)[-1][0] == digest


def test_collector_audit_changes_only(app, client, archives, tmp_path):
    from CCE.models import AuditEvent

    login(client)
    for _ in range(2):
        assert client.get("/download_content").status_code == 200
    (tmp_path / "nginx.zip").unlink()
    assert client.get("/download_content").status_code == 200
    with app.app_context():
        rows = (
            AuditEvent.query.filter_by(action="collector_state")
            .order_by(AuditEvent.id)
            .all()
        )
        assert len(rows) == 6
        assert rows[-1].target.startswith("nginx.zip:미설치:")
        assert all(len(row.target) <= 96 for row in rows)


def test_xml_preview_does_not_register(app, client):
    csrf = login(client)
    with app.app_context():
        before = UploadFile.query.count(), UploadRecord.query.count()
    xml = b'<report><ipAddress>inet 192.0.2.1</ipAddress><Code id="U-01"/><Code id="U-01"/></report>'
    response = client.post(
        "/upload_ajax",
        data={
            "csrf_token": csrf,
            "system": "linux",
            "operation": "preview",
            "xml_file": (io.BytesIO(xml), "test.xml"),
        },
    )
    assert response.status_code == 200 and "중복 1건" in response.text
    with app.app_context():
        assert (UploadFile.query.count(), UploadRecord.query.count()) == before


@pytest.mark.parametrize(
    "extra", [b'<CODE Id="KW-02"/>', b'<Code id="U-02x"/>', b'<Code Id="U-02"/>']
)
def test_partial_xml_rejected(app, client, extra):
    csrf = login(client)
    with app.app_context():
        before = UploadFile.query.count(), UploadRecord.query.count()
    xml = (
        b'<report><ipAddress>inet 192.0.2.1</ipAddress><Code id="U-01"/>'
        + extra
        + b"</report>"
    )
    assert upload(client, csrf, xml).status_code == 400
    with app.app_context():
        assert (UploadFile.query.count(), UploadRecord.query.count()) == before
