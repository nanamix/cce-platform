import json
from unittest.mock import MagicMock, patch

import click
import pytest

from CCE.aws_inventory import collect, import_assets
from CCE.models import AssetInfo, AuditEvent, IPAddress, UploadFile, UploadRecord, db
from scripts.desktop_release import newer_release
from scripts.package_desktop import notarize, signing_config

from .support import login


def test_protected_report(app, client):
    app.config["MASK_ASSET_DETAILS"] = True
    with app.app_context():
        report = UploadFile.query.one()
        report.reg_name = "alice"
        report.hostname = "host.example.invalid"
        report.ip_addresses.append(IPAddress(ip="192.0.2.75"))
        db.session.add(
            UploadRecord(
                upload_file_id=report.id,
                item_id="U-01",
                result="Weak",
                comment=report.hostname,
                data="internal-data",
                ip="192.0.2.75",
            )
        )
        db.session.commit()
        rid = report.id
    csrf = login(client)
    for path in ("/records_content", f"/file_detail?file_id={rid}"):
        response = client.get(path)
        assert response.status_code == 200 and "정보 보호" in response.text
        for raw in [
            "host.example.invalid",
            "192.0.2.75",
            "internal-data",
            "CSV 다운로드",
        ]:
            assert raw not in response.text
    assert f"file_id={rid}" not in client.get("/search?q=host.example.invalid").text
    assert (
        f"file_id={rid}" not in client.get("/records_content?keyword=192.0.2.75").text
    )
    for suffix in ("csv", "export/pdf", "export/xlsx"):
        assert (
            client.post(
                f"/reports/{rid}/{suffix}", data={"csrf_token": csrf}
            ).status_code
            == 403
        )
    admin = app.test_client()
    login(admin, "admin")
    assert "host.example.invalid" in admin.get(f"/file_detail?file_id={rid}").text


def test_tagged_inventory_only(app):
    session = MagicMock()
    account = "123456789012"
    vpc = "vpc-12345678"
    session.client.return_value.get_caller_identity.return_value = {"Account": account}
    instance = {
        "VpcId": vpc,
        "State": {"Name": "running"},
        "Tags": [
            {"Key": "CCEInventory", "Value": "enabled"},
            {"Key": "CCEPlatform", "Value": "linux"},
        ],
        "PrivateIpAddress": "192.0.2.10",
        "PrivateDnsName": "Web.Example.Invalid",
    }
    page = {"Reservations": [{"OwnerId": account, "Instances": [instance]}]}
    session.client.return_value.get_paginator.return_value.paginate.return_value = [
        {"Reservations": []},
        page,
    ]
    rows = collect(session, account, vpc)
    assert rows == [("linux", "192.0.2.10", "web.example.invalid")]
    with pytest.raises(click.ClickException):
        collect(session, "000000000000", vpc)
    instance["Tags"].pop(0)
    with pytest.raises(click.ClickException):
        collect(session, account, vpc)
    with app.app_context():
        assert import_assets(rows, False)["new"] == 1
        assert AssetInfo.query.count() == 1
        assert import_assets(rows * 2, True)["conflict"] == 2
        assert import_assets(rows, True)["new"] == 1
        assert import_assets(rows, True)["same"] == 1
        assert import_assets([("windows", rows[0][1], None)], True)["conflict"] == 1
        assert AssetInfo.query.count() == 2
        assert AuditEvent.query.filter_by(action="ec2_import").count() == 4


def test_desktop_release_selection():
    name = "cce-platform-0.10.0-linux-arm64.deb"
    release = {
        "tag_name": "desktop-v0.10.0",
        "draft": False,
        "prerelease": False,
        "assets": [{"state": "uploaded", "name": f} for f in (name, name + ".sha256")],
    }
    assert newer_release([release], "linux", "arm64") == (
        "0.10.0",
        "https://github.com/nanamix/cce-platform/releases/tag/desktop-v0.10.0",
    )
    assert newer_release([release], "linux", "x86_64") is None
    for change in [
        {"draft": True},
        {"prerelease": True},
        {"tag_name": "v0.10.0"},
        {"assets": release["assets"][:1]},
    ]:
        assert newer_release([{**release, **change}], "linux", "arm64") is None


def test_signing_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("CCE_MAC_APPLICATION_ID", "incomplete")
    with pytest.raises(ValueError):
        signing_config()
    with (
        patch(
            "scripts.package_desktop.subprocess.check_output",
            return_value=json.dumps({"status": "Invalid"}),
        ),
        patch("scripts.package_desktop.run") as run,
    ):
        with pytest.raises(RuntimeError):
            notarize(tmp_path / "test.pkg", "test")
        run.assert_not_called()


def test_encrypted_network_migration_and_search(app, client):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from CCE.schema import MIGRATIONS, upgrade_database

    with app.app_context():
        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS))
        with db.engine.begin() as conn:
            config.attributes["connection"] = conn
            command.downgrade(config, "0014")
            conn.execute(text("UPDATE asset_info SET hostname='node.example.invalid'"))
            conn.execute(text("UPDATE upload_file SET hostname='node.example.invalid'"))
            conn.execute(
                text(
                    "INSERT INTO ip_address (upload_file_id, ip) VALUES (1,'192.0.2.1')"
                )
            )
        upgrade_database()
        with db.engine.connect() as conn:
            for statement, expected in [
                ("SELECT hostname FROM asset_info", "node.example.invalid"),
                ("SELECT ip_address FROM asset_info", "192.0.2.1"),
                ("SELECT hostname FROM upload_file", "node.example.invalid"),
                ("SELECT ip FROM ip_address", "192.0.2.1"),
            ]:
                stored = conn.scalar(text(statement))
                assert expected not in stored
                assert (
                    app.extensions["reports"].decrypt(stored.encode()).decode()
                    == expected
                )
    login(client, "admin")
    assert "node.example.invalid" in client.get("/search?q=NODE").text
    assert "file_id=1" in client.get("/records_content?keyword=192.0.2").text


def test_encrypted_identifier_ddl_matches_migration():
    from sqlalchemy.dialects import mysql, postgresql, sqlite

    for dialect, expected in (
        (postgresql.dialect(), "TEXT"),
        (mysql.dialect(), "LONGTEXT"),
        (sqlite.dialect(), "VARCHAR(45)"),
    ):
        assert dialect.type_compiler.process(AssetInfo.ip_address.type) == expected


def test_empty_panels_respect_role_and_search_scope(app, client):
    login(client)
    history = client.get("/records_content").text
    assert "조회할 수 있는 점검 보고서가 없습니다" in history
    assert "페이지 1 / 0" not in history
    assert 'data-url="/xml_upload_content"' in history
    upload = client.get("/xml_upload_content").text
    assert "등록된 점검 기준이 없습니다" in upload
    assert 'data-url="/checklists"' not in upload
    admin = app.test_client()
    login(admin, "admin")
    assert 'data-url="/checklists"' in admin.get("/xml_upload_content").text
    result = admin.get("/records_content?asset_id=1&keyword=absent").text
    assert "일치하는 이력이 없습니다" in result
    assert 'data-url="/records_content?asset_id=1"' in result
    assert "첫 페이지로" in admin.get("/records_content?page=99").text
    with app.app_context():
        AssetInfo.query.delete()
        db.session.commit()
    empty = admin.get("/asset_info").text
    assert "등록된 자산이 없습니다" in empty and 'id="search-input"' not in empty
