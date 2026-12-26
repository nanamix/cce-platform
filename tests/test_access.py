import pyotp
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, update

from CCE.models import AuditEvent, Users, db
from CCE.protection import protect_app

from .support import ASSET, SAMPLE, login, token


def attempt(client, code="", username="admin"):
    return client.post(
        "/login",
        data={
            "username": username,
            "password": SAMPLE,
            "otp": code,
            "csrf_token": token(client.get("/login")),
        },
    )


def test_enrollment_replay_and_replacement(app, client, monkeypatch):
    login(client, "admin")
    app.config.update(MFA_KEY=Fernet.generate_key())
    protect_app(app)
    seed = pyotp.random_base32()
    monkeypatch.setenv("CCE_MFA_ENROLL_SECRET", seed)
    step = 1900000020
    monkeypatch.setattr("CCE.mfa.time.time", lambda: step)
    code = pyotp.TOTP(seed).at(step)
    cli = app.test_cli_runner()
    args = ["enroll-mfa", "admin"]
    assert cli.invoke(args=args, input="invalid\n").exit_code != 0
    result = cli.invoke(args=args, input=code + "\n")
    assert result.exit_code == 0, result.output
    assert seed not in result.output and code not in result.output
    assert cli.invoke(args=args).exit_code != 0
    assert client.get("/").location == "/login"
    with app.app_context():
        sealed = db.session.execute(
            select(Users.otp_token).where(Users.id == "admin")
        ).scalar_one()
        assert seed.encode() not in sealed
        assert app.extensions["mfa"].decrypt(sealed) == seed.encode()
    # Enrollment consumes the code as well. / 인증기 등록도 해당 코드를 소모한다.
    assert attempt(client, code).status_code == 200
    step += 30
    assert attempt(client).status_code == 200
    next_code = pyotp.TOTP(seed).at(step)
    assert attempt(client, next_code).status_code == 302
    assert client.get("/roles").status_code == 200
    other = app.test_client()
    assert attempt(other, next_code).status_code == 200
    assert other.get("/").location == "/login"
    new_seed = pyotp.random_base32()
    monkeypatch.setenv("CCE_MFA_ENROLL_SECRET", new_seed)
    assert (
        cli.invoke(
            args=[*args, "--replace"], input=pyotp.TOTP(new_seed).at(step) + "\n"
        ).exit_code
        == 0
    )
    assert client.get("/").location == "/login"
    step += 30
    assert attempt(client, pyotp.TOTP(new_seed).at(step)).status_code == 302
    with app.app_context():
        for row in AuditEvent.query.all():
            assert all(secret not in repr(vars(row)) for secret in [seed, new_seed])


@pytest.mark.parametrize("level", [5, 7, 9])
def test_privileged_login_requires_enrollment(app, client, level):
    app.config["REQUIRE_MFA"] = True
    with app.app_context():
        db.session.get(Users, "admin").lv = level
        db.session.commit()
    assert attempt(client).status_code == 200
    assert client.get("/").location == "/login"
    login(client)


def test_operator_and_reviewer_authorization(app, client):
    admin = login(client, "admin")
    other = app.test_client()
    old = login(other)

    def change(name, lv, version=0):
        return client.post(
            "/roles",
            data={"csrf_token": admin, "username": name, "lv": lv, "version": version},
        )

    assert other.get("/roles").status_code == 403
    assert (
        other.post(
            "/roles",
            data={"csrf_token": old, "username": "alice", "lv": 9, "version": 0},
        ).status_code
        == 403
    )
    assert change("admin", 1).status_code == 403
    assert change("alice", 8).status_code == 400
    assert change("alice", 5).status_code == 302
    assert other.get("/").location == "/login"
    csrf = login(other)
    assert (
        other.post("/asset_info", data={**ASSET, "csrf_token": csrf}).status_code == 302
    )
    assert (
        other.post("/asset_info/delete/1", data={"csrf_token": csrf}).status_code == 403
    )
    assert other.get("/file_detail?file_id=1").status_code == 404
    assert change("alice", 7).status_code == 409
    assert change("alice", 7, 1).status_code == 302
    assert other.get("/").location == "/login"
    csrf = login(other)
    report = other.get("/file_detail?file_id=1")
    assert report.status_code == 200 and "btn-download" not in report.text
    assert "자산 점검 현황" in other.get("/dashboard").text
    assert other.get("/asset_info").status_code == 403
    assert other.get("/xml_upload_content").status_code == 403
    assert other.get("/findings/evidence/1").status_code == 403
    for url in (
        "/reports/1/csv",
        "/reports/1/export/pdf",
        "/reports/1/export/xlsx",
        "/findings/1",
        "/upload_ajax",
        "/user_regi",
    ):
        assert other.post(url, data={"csrf_token": csrf}).status_code == 403
    assert other.post("/logout", data={"csrf_token": csrf}).status_code == 302
    with app.app_context():
        assert (
            AuditEvent.query.filter_by(action="manage_roles", status=302).count() == 2
        )


def test_upgrade_keeps_legacy_accounts_and_reports(app, client):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    from CCE.models import UploadFile
    from CCE.schema import upgrade_database

    with app.app_context():
        cfg = Config()
        cfg.set_main_option(
            "script_location", str(Path(__file__).resolve().parents[1] / "migrations")
        )
        with db.engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.downgrade(cfg, "0004")
            conn.execute(
                update(Users.__table__).where(Users.id == "alice").values(lv=3)
            )
        upgrade_database()
        upgrade_database()
        user = db.session.get(Users, "alice")
        assert user.lv == 3 and user.access_version == 0 and user.otp_token is None
        assert UploadFile.query.one().reg_name == "bob"
    login(client)
    assert client.get("/file_detail?file_id=1").status_code == 404


def test_invalid_mfa_configuration_never_falls_back_to_password(app, client):
    app.config["MFA_KEY"] = Fernet.generate_key()
    protect_app(app)
    with app.app_context():
        db.session.get(Users, "admin").otp_token = b"invalid"
        db.session.commit()
    assert attempt(client).status_code == 200
    app.config["MFA_KEY"] = None
    protect_app(app)
    assert attempt(client).status_code == 200
    assert client.get("/").location == "/login"
