from io import BytesIO

import pytest
from alembic import command
from alembic.config import Config
from openpyxl import load_workbook

from CCE.models import AuditEvent, Checklist, UploadFile, Users, db
from CCE.schema import MIGRATIONS, upgrade_database

from .support import HASH, SAMPLE, login

SESSION = "/api/v1/session"
REPORTS = "/api/v1/reports"
CONTROLS = "/checklists/1/controls"
MAPPING = {
    "action": "add",
    "framework": "CUSTOM",
    "edition": "2026",
    "code": "A.1",
    "title": "=1+2",
    "item_id": "U-01",
}


@pytest.fixture
def admin(app, client):
    with app.app_context():
        db.session.add(Checklist(platform="linux", name="Server", version="1"))
        db.session.add(Users(id="reviewer", lv=7, passwd=HASH))
        db.session.commit()
    return login(client, "admin")


def send(client, csrf, *items):
    rows = "".join(
        f'<Code id="{item}"><Result>{value}</Result><Comment>private-note</Comment><DATA>private-detail</DATA></Code>'
        for item, value in items
    )
    raw = f"<report><ipAddress>inet 192.0.2.1</ipAddress>{rows}</report>"
    return client.post(
        REPORTS,
        headers={"X-CSRFToken": csrf},
        data={
            "xml_file": (BytesIO(raw.encode()), "server.xml"),
            "system": "linux",
            "checklist_id": "1",
        },
    )


def test_session_and_scope(app, client):
    response = client.get(REPORTS)
    assert response.status_code == 401 and response.json["error"] == 401
    csrf = client.get(SESSION).json["csrf_token"]
    data = {"username": "alice", "password": SAMPLE}
    headers = {"X-CSRFToken": csrf}
    assert client.post(SESSION, json=data).status_code == 400
    assert (
        client.post(SESSION, json={**data, "otp": []}, headers=headers).status_code
        == 400
    )
    response = client.post(SESSION, json=data, headers=headers)
    assert response.json["role"] == "일반"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json["csrf_token"] != csrf
    assert client.get(REPORTS).json["total"] == 0
    assert client.get(REPORTS + "/1").status_code == 404
    assert client.get("/api/v1/assets").status_code == 403
    assert client.get(CONTROLS).status_code == 403
    assert client.delete(SESSION, headers=headers).status_code == 400
    headers = {"X-CSRFToken": response.json["csrf_token"]}
    assert client.post(REPORTS, json={}, headers=headers).status_code == 415
    assert client.delete(SESSION, headers=headers).status_code == 204
    assert client.get(REPORTS).status_code == 401
    with app.app_context():
        assert AuditEvent.query.filter_by(action="api_login", status=200).count() == 1
        assert AuditEvent.query.filter_by(action="api_csrf").count() == 1


def test_api_mfa_and_shared_login_limit(app, client):
    app.config.update(REQUIRE_MFA=True, LOGIN_ACCOUNT_LIMIT=1)
    csrf = client.get(SESSION).json["csrf_token"]
    data = {"username": "admin", "password": SAMPLE}
    assert (
        client.post(SESSION, json=data, headers={"X-CSRFToken": csrf}).status_code
        == 401
    )
    response = client.post("/login", data={**data, "csrf_token": csrf})
    assert response.status_code == 429 and int(response.headers["Retry-After"]) > 0


def test_health_reports_schema_mismatch_without_logging(app, client):
    assert client.get("/healthz").json == {"status": "ok"}
    with app.app_context():
        config = Config()
        config.set_main_option("script_location", MIGRATIONS)
        with db.engine.begin() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, "0005")
    response = client.get("/healthz")
    assert response.status_code == 503 and response.json == {"status": "unavailable"}
    with app.app_context():
        # Revision 0005 predates the audit MAC. Only select a historical column.
        # 리비전 0005에는 감사 MAC이 없으므로 당시 존재한 열만 조회한다.
        assert db.session.query(AuditEvent.id).first() is None
        db.session.remove()
        upgrade_database()
        old = UploadFile.query.one()
        assert old.filename == "private.xml" and not old.controls_applied
    assert client.get("/healthz").status_code == 200


def test_control_editor(client, admin):
    def post(**fields):
        return client.post(
            CONTROLS, data={"csrf_token": admin, **MAPPING, **fields}
        ).status_code

    assert post(action="publish") == 400
    assert post(item_id="KW-01") == 400
    assert post(framework="unknown") == 400
    assert post(title="") == 400
    assert post() == 302
    assert post() == 409
    assert post(title="changed", item_id="U-02") == 409
    assert post(action="remove", mapping_id=2) == 404
    assert post(action="remove", mapping_id=1) == 302
    assert post(action="publish") == 400
    assert post() == 302
    assert client.get("/api/v1/checklists/1").json["controls"] == []
    assert post(action="publish") == 302
    assert post(item_id="U-02") == 409
    assert post(action="remove", mapping_id=1) == 409
    assert client.get("/api/v1/checklists/1").json["controls"][0]["code"] == "A.1"


def test_publication_preserves_history_and_export(app, client, admin):
    old = send(client, admin, ("U-01", "Good"))
    assert old.status_code == 201 and not old.json["controls_applied"]
    for item in ["U-01", "U-02"]:
        assert (
            client.post(
                CONTROLS, data={"csrf_token": admin, **MAPPING, "item_id": item}
            ).status_code
            == 302
        )
    assert (
        client.post(
            CONTROLS, data={"csrf_token": admin, "action": "publish"}
        ).status_code
        == 302
    )
    assert client.get(old.location).json["controls"] == []
    good = ("U-01", "Good")
    second = ("U-02", "Good")
    for rows, expected in [
        ([good, second], "good"),
        ([good], "review"),
        ([good, good, second], "review"),
        ([good, ("U-02", "Info")], "review"),
        ([good, ("U-01", "Weak")], "weak"),
    ]:
        created = send(client, admin, *rows)
        assert created.status_code == 201 and created.json["controls_applied"]
        detail = client.get(created.location)
        assert detail.json["controls"][0]["verdict"] == expected
        assert "private-" not in detail.text and "192.0.2.1" not in detail.text
    rid = created.json["id"]
    assert "통제별 점검 결과" in client.get(f"/file_detail?file_id={rid}").text
    result = client.post(f"/reports/{rid}/export/xlsx", data={"csrf_token": admin})
    book = load_workbook(BytesIO(result.data))
    sheet = book["통제별 결과"]
    assert sheet["D2"].data_type == "s" and sheet["F2"].value == "취약"
    book.close()
    with app.app_context():
        assert (
            AuditEvent.query.filter_by(action="api_submit_report", status=201).count()
            == 6
        )


def test_api_roles_and_pagination(app, client, admin):
    assert client.get("/api/v1/assets").json["total"] == 1
    assert send(client, admin, ("U-01", "Weak")).status_code == 201
    assert client.get("/api/v1/findings/1").json["item_id"] == "U-01"
    page = client.get(REPORTS + "?page=2&per_page=1").json
    assert page["total"] == 2 and page["items"][0]["id"] == 1
    for args in ("page=0", "page=bad", "per_page=101"):
        assert client.get(REPORTS + "?" + args).status_code == 400
    assert client.get(REPORTS + "/2147483648").status_code == 404
    reviewer = app.test_client()
    csrf = login(reviewer, "reviewer")
    assert reviewer.get("/api/v1/findings").json["total"] == 1
    assert reviewer.get(REPORTS).json["total"] == 2
    assert reviewer.get("/api/v1/assets").status_code == 403
    assert send(reviewer, csrf, ("U-02", "Good")).status_code == 403
    alice = app.test_client()
    csrf = login(alice)
    assert alice.get("/api/v1/findings/1").status_code == 404
    assert alice.get("/api/v1/findings").json["total"] == 0
    own = send(alice, csrf, ("U-02", "Good"))
    assert "asset_id" not in alice.get(own.location).json
    assert alice.get(REPORTS).json["total"] == 1


def test_control_evidence_zip(app, client, admin):
    import json
    from hashlib import sha256
    from zipfile import ZipFile

    old = send(client, admin, ("U-01", "Good")).json["id"]
    assert (
        client.post(f"/reports/{old}/evidence", data={"csrf_token": admin}).status_code
        == 409
    )
    for framework, item in (
        ("ISMS-P", "U-01"),
        ("ISMS-P", "U-02"),
        ("ISO 27001", "U-03"),
        ("CUSTOM", "U-04"),
    ):
        assert (
            client.post(
                CONTROLS,
                data={
                    "csrf_token": admin,
                    **MAPPING,
                    "framework": framework,
                    "item_id": item,
                },
            ).status_code
            == 302
        )
    assert (
        client.post(
            CONTROLS, data={"csrf_token": admin, "action": "publish"}
        ).status_code
        == 302
    )
    rid = send(client, admin, ("U-01", "Good"), ("U-03", "Weak")).json["id"]
    path = f"/reports/{rid}/evidence"
    assert "통제별 증적 ZIP" in client.get(f"/file_detail?file_id={rid}").text
    assert client.post(path).status_code == 400
    for name in ("alice", "reviewer"):
        other = app.test_client()
        csrf = login(other, name)
        assert other.post(path, data={"csrf_token": csrf}).status_code == 403
    response = client.post(path, data={"csrf_token": admin})
    assert response.status_code == 200 and response.mimetype == "application/zip"
    assert response.headers["Cache-Control"] == "no-store"
    with ZipFile(BytesIO(response.data)) as z:
        manifest = json.loads(z.read("manifest.json"))
        assert manifest["control_count"] == 2 and manifest["report_id"] == rid
        assert set(z.namelist()) == {
            "manifest.json",
            "index.xlsx",
            "controls/0001.json",
            "controls/0002.json",
        }
        for key, digest in manifest["sha256"].items():
            assert sha256(z.read(key)).hexdigest() == digest
        raw = b"".join(z.read(name) for name in z.namelist() if name.endswith(".json"))
        assert all(
            s not in raw for s in (b"private-", b"192.0.2.1", b"CUSTOM", b"admin")
        )
        rows = [json.loads(z.read(f"controls/{i:04d}.json")) for i in (1, 2)]
        assert {r["framework"]: r["verdict"] for r in rows} == {
            "ISMS-P": "review",
            "ISO 27001": "weak",
        }
        assert any(item["missing"] for r in rows for item in r["items"])
        book = load_workbook(BytesIO(z.read("index.xlsx")))
        assert book.active["D2"].data_type == "s" and book.active["D2"].value == "=1+2"
        book.close()
    with app.app_context():
        assert (
            AuditEvent.query.filter_by(action="evidence_package", status=200)
            .one()
            .target
            == f"{rid}:2"
        )
