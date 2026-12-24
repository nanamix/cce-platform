import io
from datetime import timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import text

from CCE.models import AuditEvent, Checklist, Finding, FindingEvent, UploadFile, db
from CCE.remediation import kst, now_utc, today

from .support import login


@pytest.fixture()
def admin(app, client):
    with app.app_context():
        for version in ("1", "2"):
            db.session.add(
                Checklist(platform="linux", name="Baseline", version=version)
            )
        db.session.commit()
    return login(client, "admin")


def report(
    client,
    csrf,
    result="Weak",
    when=None,
    checklist="1",
    ip="192.0.2.1",
    item="U-01",
    duplicate=False,
):
    row = f'<Code id="{item}"><Result>{result}</Result></Code>'
    raw = f"<report><ipAddress>inet {ip}</ipAddress>{row * (2 if duplicate else 1)}</report>"
    return client.post(
        "/upload_ajax",
        data={
            "csrf_token": csrf,
            "system": "linux",
            "checklist_id": checklist,
            "checked_at": when or "",
            "xml_file": (io.BytesIO(raw.encode()), "check.xml"),
        },
    )


def change(client, csrf, action, version, **fields):
    return client.post(
        "/findings/1",
        data={"csrf_token": csrf, "version": version, "action": action, **fields},
    )


def assign(client, csrf):
    return change(
        client,
        csrf,
        "assign",
        1,
        assignee="alice",
        severity="high",
        due=today().isoformat(),
    )


def measured(minutes):
    return kst(now_utc() - timedelta(minutes=minutes)).replace(" ", "T")


@pytest.fixture()
def pending(client, admin):
    assert report(client, admin, when=measured(90)).status_code == 200
    assert assign(client, admin).status_code == 302
    assert change(client, admin, "start", 2).status_code == 302
    with patch(
        "CCE.remediation.now_utc", return_value=now_utc() - timedelta(minutes=60)
    ):
        assert change(client, admin, "request", 3, note="configured").status_code == 302
    return admin


def test_scope_manual_link_duplicate_and_snapshot(client, app, admin):
    assert report(client, admin, checklist="").status_code == 200
    assert report(client, admin, ip="192.0.2.8", duplicate=True).status_code == 200
    assert "조건에 맞는" in client.get("/findings").text
    path = "/reports/3/asset"
    for _ in range(2):
        assert (
            client.post(path, data={"csrf_token": admin, "asset_id": 1}).status_code
            == 302
        )
    assert (
        client.post(path, data={"csrf_token": admin, "asset_id": 0}).status_code == 409
    )
    assert "조치 보기" in report(client, admin).text
    assert report(client, admin, checklist="2").status_code == 200
    assert "1 / 1대" in client.get("/dashboard").text
    with app.app_context():
        assert Finding.query.count() == FindingEvent.query.count() == 2


@pytest.mark.parametrize(
    "raw",
    ["bad", "9999-01-01T00:00", "2026-03-04", "2026-05-01T11:22Z", "0001-01-01T00:00"],
)
def test_invalid_time(client, admin, raw):
    assert report(client, admin, when=raw).status_code == 400


def test_authorization_evidence_and_validation(client, app, admin):
    report(client, admin)
    other = app.test_client()
    csrf = login(other)
    assert other.get("/findings/1").status_code == 404
    assert "U-01" not in other.get("/findings").text
    assert "자산 점검 현황" not in other.get("/dashboard").text
    assert change(other, csrf, "start", 1).status_code == 404
    assert client.post("/findings/1").status_code == 400
    assert (
        change(
            client,
            admin,
            "assign",
            1,
            assignee="unknown",
            due=str(today()),
            severity="low",
        ).status_code
        == 400
    )
    assert assign(client, admin).status_code == 302
    assert assign(client, admin).status_code == 409
    assert "U-01" in other.get("/findings?state=active&severity=high").text
    assert other.get("/file_detail?file_id=2").status_code == 404
    assert (
        change(other, csrf, "except", 2, note="attempt", until=str(today())).status_code
        == 403
    )
    assert change(other, csrf, "start", 2).status_code == 302
    assert change(other, csrf, "request", 3, note="").status_code == 400
    for raw, name in [
        (b"bad", "sample.bin"),
        (b"X" * 65537, "large.txt"),
        (b"\x00", "nul.txt"),
        (b"\xff", "bad.txt"),
        (b"password=redacted", "info.txt"),
    ]:
        assert (
            change(
                other, csrf, "request", 3, note="test", evidence=(io.BytesIO(raw), name)
            ).status_code
            == 400
        )
    assert (
        change(
            other,
            csrf,
            "request",
            3,
            note="<proof>",
            evidence=(io.BytesIO(b"evidence body"), "sample.txt"),
        ).status_code
        == 302
    )
    assert change(other, csrf, "close", 4, note="self").status_code == 403
    assert "&lt;proof&gt;" in client.get("/findings/1").text
    assert other.get("/findings/evidence/4").status_code == 403
    response = client.get("/findings/evidence/4")
    assert (
        response.data == b"evidence body"
        and "attachment" in response.headers["Content-Disposition"]
    )
    with app.app_context():
        row = db.session.execute(
            text("SELECT note,evidence FROM finding_event WHERE id=4")
        ).one()
        assert "proof" not in row.note and "evidence body" not in row.evidence
        assert (
            AuditEvent.query.filter_by(
                action="finding_detail", target="1:request", status=302
            ).count()
            == 1
        )
    assert change(client, admin, "return", 4, note="more evidence").status_code == 302


@pytest.mark.parametrize(
    "fields",
    [
        {"when": None},
        {"when": "old"},
        {"checklist": "2"},
        {"ip": "192.0.2.30"},
        {"item": "U-02"},
        {"result": "Info"},
        {"duplicate": True},
    ],
)
def test_reject_unqualified_recheck(client, pending, fields):
    data = {"when": measured(30), "result": "Good", **fields}
    if data["when"] == "old":
        data["when"] = measured(75)
    assert report(client, pending, **data).status_code == 200
    assert "완료 가능한 근거가 없습니다" in client.get("/findings/1").text
    assert (
        change(client, pending, "close", 4, note="approve", report_id=3).status_code
        == 400
    )


def test_recheck_approval_latest_and_recurrence(client, app, pending):
    report(client, pending, "Good", measured(45))
    assert "Good 확인" in client.get("/findings/1").text
    report(client, pending, "Info", measured(35))
    assert (
        change(client, pending, "close", 4, note="approve", report_id=3).status_code
        == 400
    )
    report(client, pending, "Good", measured(30))
    assert (
        change(client, pending, "close", 4, note="approve", report_id=3).status_code
        == 400
    )
    assert (
        change(client, pending, "close", 4, note="approve", report_id=5).status_code
        == 302
    )
    for when in (measured(40), None):
        report(client, pending, when=when)
    assert "U-01" in client.get("/findings?state=closed").text
    for _ in range(2):
        report(client, pending, when=measured(15))
    assert "재발 1회" in client.get("/findings?state=recurred").text
    with app.app_context():
        row = Finding.query.one()
        assert row.state == "new" and row.assignee is None and row.due is None
        assert row.sla_due is None
        closed = FindingEvent.query.filter_by(action="close").one()
        assert (
            closed.sla_due
            == FindingEvent.query.filter_by(action="assign").one().sla_due
        )
        assert closed.sla_due and closed.checked_at
        assert [e.action for e in FindingEvent.query.order_by(FindingEvent.id)] == [
            "detected",
            "assign",
            "start",
            "request",
            "close",
            "recurred",
        ]


def test_recheck_weak(client, pending):
    report(client, pending, when=measured(30))
    assert "재점검 취약" in client.get("/findings/1").text
    assert "U-01" in client.get("/findings?state=working").text


def test_exception_deadline_and_filters(client, admin):
    report(client, admin)
    assign(client, admin)
    assert (
        change(
            client, admin, "except", 2, until=str(today()), note="temporary"
        ).status_code
        == 302
    )
    assert "U-01" in client.get("/findings?state=exception").text
    assert "U-01" not in client.get("/findings?state=active").text
    with patch("CCE.findings.today", return_value=today() + timedelta(days=1)):
        assert "U-01" in client.get("/findings?state=expired").text
        assert "기한 초과" in client.get("/findings?state=overdue").text
        assert "예외 만료<b>1건" in client.get("/dashboard").text
    assert client.get("/findings?severity=invalid").status_code == 400


def test_retention_preserves_history(client, app, admin):
    report(client, admin, when=measured(50))
    with app.app_context():
        db.session.get(UploadFile, 2).upload_time = now_utc() - timedelta(days=100)
        db.session.commit()
    result = app.test_cli_runner().invoke(args=["retention", "--apply"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        event = FindingEvent.query.one()
        assert event.report_id is None and event.checked_at
        assert Finding.query.count() == 1
    assert (
        client.post("/asset_info/delete/1", data={"csrf_token": admin}).status_code
        == 409
    )
    assert "0 / 1대" in client.get("/dashboard").text


def test_same_timestamp_requires_new_recheck(client, pending):
    when = measured(10)
    report(client, pending, "Good", when)
    report(client, pending, "Good", when)
    assert "Good 확인" not in client.get("/findings/1").text
    assert (
        change(client, pending, "close", 4, note="approval", report_id=3).status_code
        == 400
    )


def test_actions_and_findings_rollback_with_audit(client, app, admin, tmp_path):
    from sqlalchemy.exc import SQLAlchemyError

    with patch.object(db.session, "commit", side_effect=SQLAlchemyError):
        assert report(client, admin).status_code == 500
    assert not list(tmp_path.glob("*.xml.enc"))
    with app.app_context():
        assert Finding.query.count() == FindingEvent.query.count() == 0
        assert UploadFile.query.count() == 1
    report(client, admin)
    with patch.object(db.session, "commit", side_effect=SQLAlchemyError):
        assert assign(client, admin).status_code == 500
    with app.app_context():
        assert Finding.query.one().state == "new"
        assert FindingEvent.query.count() == 1


def test_upgrade_existing_reports_without_inventing_check_time(app, client, admin):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    from CCE.schema import upgrade_database

    with app.app_context():
        cfg = Config()
        cfg.set_main_option(
            "script_location", str(Path(__file__).resolve().parents[1] / "migrations")
        )
        with db.engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.downgrade(cfg, "0003")
            conn.execute(
                text("UPDATE upload_file SET asset_id=1, checklist_id=1 WHERE id=1")
            )
            conn.execute(
                text(
                    "INSERT INTO upload_record (upload_file_id,item_id,result,ip) VALUES (1,'U-01','Weak','192.0.2.1')"
                )
            )
        upgrade_database()
        upgrade_database()
        assert UploadFile.query.one().checked_at is None
        assert Finding.query.count() == 0
    assert (
        client.post(
            "/reports/1/asset", data={"csrf_token": admin, "asset_id": 1}
        ).status_code
        == 302
    )
    assert "U-01" in client.get("/findings?state=new").text


def test_policy_and_deadlines(client, app, admin):
    data = {
        "csrf_token": admin,
        "version": 0,
        "critical": 0,
        "high": 2,
        "medium": 10,
        "low": 60,
    }
    other = app.test_client()
    csrf = login(other)
    assert (
        other.post("/sla-policy", data={**data, "csrf_token": csrf}).status_code == 403
    )
    for invalid in ({"low": 3651}, {"critical": -1}, {"medium": 1}, {"high": "bad"}):
        assert client.post("/sla-policy", data={**data, **invalid}).status_code == 400
    assert client.post("/sla-policy", data=data).status_code == 302
    assert client.post("/sla-policy", data=data).status_code == 409
    assert "높음 2일" in client.get("/dashboard").text
    assert report(client, admin).status_code == 200
    assert "U-01" in client.get("/findings?state=sla_unset").text
    assert "U-01" not in other.get("/findings?state=sla_unset").text

    def set_due(version, severity, due=""):
        return change(
            client,
            admin,
            "assign",
            version,
            assignee="alice",
            severity=severity,
            due=due,
        ).status_code

    assert set_due(1, "unrated") == 400
    assert set_due(1, "high") == 302
    deadline = (today() + timedelta(days=2)).isoformat()
    row = other.get("/api/v1/findings/1").json
    assert row["due"] == row["sla_due"] == deadline
    assert "U-01" in other.get("/findings?state=sla_week").text
    assert set_due(2, "low", str(today() + timedelta(days=60))) == 302
    assert other.get("/api/v1/findings/1").json["sla_due"] == deadline
    assert set_due(3, "critical") == 302
    assert "U-01" in other.get("/findings?state=sla_today").text
    assert "U-01" not in other.get("/findings?state=sla_week").text
    with app.app_context():
        assert (
            AuditEvent.query.filter_by(action="save_policy", status=302).one().target
            == "1:0,2,10,60"
        )


def test_sla_exclusions_and_digest(client, app, admin):
    from CCE.notifications import digest

    report(client, admin)
    assert assign(client, admin).status_code == 302
    with app.app_context():
        row = Finding.query.one()
        row.sla_due = today() - timedelta(days=1)
        row.due = today() + timedelta(days=1)
        db.session.commit()
        assert "SLA 초과 1건" in digest(today())
    assert "U-01" in client.get("/findings?state=sla_late").text
    assert "U-01" not in client.get("/findings?state=overdue").text
    with app.app_context():
        row = Finding.query.one()
        for state in ("closed", "exception"):
            row.state = state
            row.exception_until = today()
            db.session.commit()
            assert digest(today()) is None
            assert "U-01" not in client.get("/findings?state=sla_late").text
        assert "SLA 초과 1건" in digest(today() + timedelta(days=1))


def test_migrate_open_deadlines_only(client, app, admin):
    from alembic import command
    from alembic.config import Config

    from CCE.schema import MIGRATIONS, upgrade_database

    report(client, admin)
    assert assign(client, admin).status_code == 302
    with app.app_context():
        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS))
        with db.engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.downgrade(cfg, "0010")
        upgrade_database()
        assert Finding.query.one().sla_due == today()
        assert all(e.sla_due is None for e in FindingEvent.query.all())
