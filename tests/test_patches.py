from datetime import timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import text, update

from CCE.models import CVE, AuditEvent, PatchEvent, PatchRequest, Users, db
from CCE.remediation import now_utc

from .support import HASH, login

NAME = "CVE-2099-00001"


@pytest.fixture
def people(app):
    now = now_utc()
    with app.app_context():
        db.session.add(
            CVE(
                id=NAME, modified=now, published=now, severity="high", status="Analyzed"
            )
        )
        for name, level in (("owner", 5), ("other", 5), ("viewer", 7), ("second", 9)):
            db.session.add(Users(id=name, lv=level, passwd=HASH))
        db.session.commit()
    sessions = {}

    def session(name):
        if name not in sessions:
            browser = app.test_client()
            sessions[name] = (browser, login(browser, name))
        return sessions[name]

    def send(name, action="request", version=1, **kwargs):
        browser, csrf = session(name)
        data = {
            "csrf_token": csrf,
            "version": version,
            "action": action,
            "asset_id": 1,
            "cve_id": NAME,
            "revision": now.isoformat(),
            "note": "목표 버전 2.1",
            "rollback": "원복 계획",
            **kwargs,
        }
        return browser.post(
            "/patches" if action == "request" else "/patches/1", data=data
        )

    return session, send


def test_review_lifecycle(app, people):
    session, send = people
    owner, csrf = session("owner")
    assert "패치 요청" in owner.get("/cves").text
    assert "복구 계획" in owner.get("/patches?cve_id=" + NAME).text
    response = send("owner")
    assert response.status_code == 302 and response.location == "/patches/1"
    assert send("owner").status_code == 409
    assert send("owner", "apply").status_code == 403
    assert send("admin", "return").status_code == 302
    assert send("owner", "resubmit", 2, rollback="").status_code == 400
    assert send("owner", "resubmit", 2).status_code == 302
    assert send("admin", "approve", 1).status_code == 409
    assert send("admin", "approve", 3).status_code == 302
    assert send("admin", "apply", 4).status_code == 403
    assert (
        send("owner", "apply", 4, note="설치 결과 <script>bad()</script>").status_code
        == 302
    )
    assert send("owner", "verify", 5).status_code == 403
    assert send("admin", "verify", 5, note="검증 완료").status_code == 302
    assert send("admin", "return", 6).status_code == 403
    detail = owner.get("/patches/1")
    assert "검증 완료" in detail.text and "&lt;script&gt;" in detail.text
    assert NAME in owner.get("/patches?state=verified").text
    assert NAME not in owner.get("/patches?state=pending").text
    with app.app_context():
        row = db.session.get(PatchRequest, 1)
        assert row.state == "verified" and row.active is None and row.version == 6
        assert PatchEvent.query.count() == 6
        assert (
            AuditEvent.query.filter_by(action="patch_detail", status=302).count() == 5
        )
        assert "원복 계획" in db.session.get(PatchEvent, 1).note
        saved = db.session.execute(text("SELECT note FROM patch_event")).scalars().all()
        assert all("목표" not in item and "설치" not in item for item in saved)
    assert send("other").status_code == 302
    admin, admin_csrf = session("admin")
    assert (
        admin.post("/asset_info/delete/1", data={"csrf_token": admin_csrf}).status_code
        == 409
    )


def test_approval_separation_and_visibility(people):
    session, send = people
    assert send("admin").status_code == 302
    assert send("admin", "approve").status_code == 403
    assert send("viewer", "approve").status_code == 403
    assert send("second", "approve").status_code == 302
    assert send("admin", "apply", 2).status_code == 302
    assert send("admin", "verify", 3).status_code == 403
    assert send("second", "verify", 3).status_code == 302
    assert session("other")[0].get("/patches/1").status_code == 404
    assert NAME not in session("other")[0].get("/patches").text
    assert "원복 계획" in session("viewer")[0].get("/patches/1").text
    assert session("alice")[0].get("/patches").status_code == 403
    assert send("alice").status_code == 403
    assert send("viewer").status_code == 403


def test_bad_input_and_revoked_session(app, people):
    _, send = people
    assert send("owner", csrf_token="").status_code == 400
    assert send("owner", asset_id=0).status_code == 400
    assert send("owner", note=" ").status_code == 400
    assert send("owner", rollback="password: fake").status_code == 400
    assert send("owner", note="x" * 1001).status_code == 400
    assert send("owner", revision="stale").status_code == 409

    def revoke():
        db.session.execute(
            update(Users.__table__).where(Users.id == "owner").values(lv=1)
        )

    with patch("CCE.patches.write_lock", side_effect=revoke):
        assert send("owner").status_code == 403
    with app.app_context():
        assert not PatchRequest.query.count()
        assert not PatchEvent.query.count()


def test_changed_or_withdrawn_cve(app, people):
    _, send = people
    assert send("owner").status_code == 302
    assert send("admin", "approve").status_code == 302
    with app.app_context():
        item = db.session.get(CVE, NAME)
        item.modified += timedelta(seconds=30)
        db.session.commit()
        revision = item.modified.isoformat()
    assert send("owner", "apply", 2).status_code == 403
    assert send("admin", "return", 2).status_code == 302
    assert send("owner", "resubmit", 3).status_code == 409
    assert send("owner", "resubmit", 3, revision=revision).status_code == 302
    with app.app_context():
        db.session.get(CVE, NAME).severity = "rejected"
        db.session.commit()
    assert send("admin", "approve", 4).status_code == 403
    assert send("owner", "cancel", 4).status_code == 302
    assert send("owner", revision=revision).status_code == 409


def test_verify_requires_current_revision(app, people):
    _, send = people
    assert send("owner").status_code == 302
    assert send("admin", "approve").status_code == 302
    assert send("owner", "apply", 2).status_code == 302
    with app.app_context():
        db.session.get(CVE, NAME).modified += timedelta(seconds=1)
        db.session.commit()
    assert send("admin", "verify", 3).status_code == 403
    assert send("admin", "return", 3).status_code == 302


def test_patch_note_key_rotation(app, people):
    from cryptography.fernet import Fernet

    from CCE.models import UploadFile
    from CCE.protection import protect_app

    _, send = people
    assert send("owner").status_code == 302
    with app.app_context():
        db.session.delete(db.session.get(UploadFile, 1))
        db.session.commit()
    app.config.update(
        PREVIOUS_REPORT_KEY=app.config["REPORT_KEY"], REPORT_KEY=Fernet.generate_key()
    )
    protect_app(app)
    result = app.test_cli_runner().invoke(args=["rotate-reports", "--apply"])
    assert result.exit_code == 0 and "fields=1" in result.output
    app.config.update(PREVIOUS_REPORT_KEY=None)
    protect_app(app)
    with app.app_context():
        assert "원복 계획" in PatchEvent.query.one().note
