import json
import secrets
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest
from flask import g

from CCE.agents import FORMAT
from CCE.findings import monthly_trend
from CCE.models import (
    AgentSchedule,
    Checklist,
    Delivery,
    Finding,
    FindingEvent,
    UploadFile,
    Users,
    db,
)
from CCE.notifications import CHANNELS, claim, digest, email_digest, webhook
from CCE.remediation import now_utc, today
from scripts import agent

from .support import HASH, login

BASE = "https://localhost"
ROUTE = "/api/v1/agent/"
XML = b'<report><ipAddress>inet 192.0.2.1</ipAddress><Code id="U-01"><Result>Weak</Result></Code></report>'
REGISTER = ["agent-register", "1", "1"]


@pytest.fixture
def registered(app, monkeypatch):
    key = secrets.token_urlsafe(36)
    monkeypatch.setenv("CCE_AGENT_TOKEN", key)
    monkeypatch.setenv("CCE_SECRET_KEY", app.secret_key)
    with app.app_context():
        db.session.add(Checklist(platform="linux", name="Demo", version="v1"))
        db.session.add(Users(id="reader", lv=7, passwd=HASH))
        db.session.commit()
    result = app.test_cli_runner().invoke(args=REGISTER)
    assert result.exit_code == 0 and key not in result.output
    with app.app_context():
        row = AgentSchedule.query.one()
        assert row.credential != key
        return {
            "Authorization": "Bearer " + key,
            "X-Checked-At": row.started.strftime(FORMAT),
        }


def submit(client, headers, body=XML, base=BASE):
    return client.post(
        ROUTE + "reports",
        base_url=base,
        headers=headers,
        content_type="application/xml",
        data=body,
    )


def test_machine_scope_and_replay(app, client, registered):
    headers = registered
    assert submit(client, headers, base="http://localhost").status_code == 400
    assert (
        client.get("/api/v1/reports", headers=headers, base_url=BASE).status_code == 401
    )
    assert (
        client.get(ROUTE + "schedule", headers=headers, base_url=BASE).json[
            "last_checked"
        ]
        is None
    )
    assert (
        submit(client, headers, XML.replace(b"192.0.2.1", b"192.0.2.2")).status_code
        == 409
    )
    assert submit(client, headers, b"not XML").status_code == 400
    for stamp in ("20250101", "20010101T000000Z", "29990101T000000Z"):
        assert submit(client, {**headers, "X-Checked-At": stamp}).status_code == 400
    assert submit(client, headers).status_code == 201
    assert submit(client, headers).json == {"status": "duplicate"}
    assert submit(client, headers, XML.replace(b"Weak", b"Good")).status_code == 409
    with app.app_context():
        report = UploadFile.query.filter_by(match_status="agent").one()
        rid = report.id
        assert report.asset_id == report.checklist_id == 1
        assert report.reg_name is None and Finding.query.count() == 1
        assert AgentSchedule.query.one().last_checked == report.checked_at
    login(client)
    assert client.get(f"/api/v1/reports/{rid}").status_code == 404
    assert client.get("/schedules").status_code == 403
    admin = app.test_client()
    csrf = login(admin, "admin")
    assert submit(admin, {}).status_code == 401
    assert (
        admin.post(
            f"/reports/{rid}/asset", data={"asset_id": 0, "csrf_token": csrf}
        ).status_code
        == 409
    )
    assert admin.post("/api/v1/reports").status_code == 400


def test_expiry_rotation_and_revoke(app, client, registered, monkeypatch):
    runner = app.test_cli_runner()
    assert runner.invoke(args=REGISTER).exit_code != 0
    assert runner.invoke(args=[*REGISTER, "--replace"]).exit_code != 0
    with app.app_context():
        row = AgentSchedule.query.one()
        row.started = now_utc() - timedelta(days=3)
        row.expires = now_utc() - timedelta(days=1)
        db.session.commit()
    assert submit(client, registered).status_code == 401
    login(client, "reader")
    view = client.get("/schedules")
    assert "점검 지연" in view.text and "만료" in view.text
    assert registered["Authorization"].split()[1] not in view.text
    new = secrets.token_urlsafe(36)
    monkeypatch.setenv("CCE_AGENT_TOKEN", new)
    assert runner.invoke(args=[*REGISTER, "--replace"]).exit_code == 0
    assert submit(client, registered).status_code == 401
    headers = {**registered, "Authorization": "Bearer " + new}
    assert submit(client, headers).status_code == 201
    assert runner.invoke(args=["agent-revoke", "1", "1"]).exit_code == 0
    assert submit(client, headers).status_code == 401
    with app.app_context():
        assert not AgentSchedule.query.count()
        assert UploadFile.query.filter_by(match_status="agent").count() == 1


@pytest.mark.parametrize("args", [[], ["--send", "--watch", "15"]])
def test_agent_bridge_preserves_arguments(monkeypatch, tmp_path, args):
    inbox = str(tmp_path / "inbox ; echo")
    binary = str(tmp_path / "cce-ops")
    monkeypatch.setenv("CCE_OPS_BIN", binary)
    monkeypatch.setattr("sys.argv", ["scripts/agent.py", inbox, *args])
    with patch("scripts.agent.os.execv") as execute:
        agent.main()
        execute.assert_called_once_with(binary, [binary, "agent", inbox, *args])


def test_agent_bridge_uses_path_and_rejects_relative_override(monkeypatch):
    monkeypatch.setattr("sys.argv", ["scripts/agent.py", "reports"])
    with (
        patch("scripts.agent.os.execv") as execute,
        patch("scripts.agent.shutil.which", return_value="/opt/cce-ops"),
    ):
        agent.main()
        execute.assert_called_once_with(
            "/opt/cce-ops", ["/opt/cce-ops", "agent", "reports"]
        )
        monkeypatch.setenv("CCE_OPS_BIN", "./cce-ops")
        with pytest.raises(SystemExit, match="CCE_OPS_BIN"):
            agent.main()
        assert execute.call_count == 1


@pytest.fixture
def scheduled(app, registered):
    with app.app_context():
        row = AgentSchedule.query.one()
        row.started = now_utc() - timedelta(days=3)
        row.expires = now_utc() - timedelta(days=1)
        db.session.commit()


def test_channels_preview_payload_and_receipts(app, scheduled, monkeypatch):
    for name, value in {
        "SLACK_WEBHOOK": "https://hooks.slack.com/services/demo",
        "DISCORD_WEBHOOK": "https://discord.com/api/webhooks/demo",
        "TEAMS_WEBHOOK": "https://demo.environment.api.powerplatform.com/powerautomate/automations/direct/workflows/demo/triggers/manual/paths/invoke?test=1",
        "SMTP_HOST": "smtp.example.invalid",
        "SMTP_USER": "sender",
        "SMTP_PASSWORD": secrets.token_urlsafe(24),
        "MAIL_FROM": "sender@example.invalid",
        "MAIL_TO": "team@example.invalid",
    }.items():
        monkeypatch.setenv("CCE_" + name, value)
    args = ["notify"]
    for channel in CHANNELS:
        args += ["--channel", channel]
    runner = app.test_cli_runner()
    with (
        patch("CCE.notifications.HTTPSConnection") as https,
        patch("CCE.notifications.smtplib.SMTP_SSL") as smtp,
    ):
        conn = https.return_value
        conn.getresponse.return_value.__enter__.return_value.status = 204
        preview = runner.invoke(args=args)
        assert "점검 지연 1건" in preview.output and "키 만료 1건" in preview.output
        assert "192.0.2.1" not in preview.output
        assert not https.called and not smtp.called
        sent = runner.invoke(args=[*args, "--send"])
        assert sent.exit_code == 0 and sent.output.count("sent") == 4
        repeated = runner.invoke(args=[*args, "--send"])
        assert repeated.output.count("skipped") == 4
        slack, discord, teams = [
            json.loads(call.kwargs["body"]) for call in conn.request.call_args_list
        ]
        assert slack["text"] == discord["content"] == preview.output.strip()
        assert discord["allowed_mentions"] == {"parse": []}
        assert teams["attachments"][0]["content"]["body"][0]["text"] == slack["text"]
        assert conn.request.call_args.args[1].endswith("?test=1")
        smtp.assert_called_once()
        outbound = smtp.return_value.__enter__.return_value
        outbound.login.assert_called_once()
        mail = outbound.send_message.call_args.args[0]
        assert (
            mail["To"] == "team@example.invalid"
            and mail.get_content().strip() == slack["text"]
        )
    with app.app_context():
        assert Delivery.query.filter_by(state="sent").count() == 4


def test_failure_isolation_and_retry(app, scheduled):
    runner = app.test_cli_runner()
    args = ["notify", "--send", "--channel", "email", "--channel", "slack"]
    with (
        patch("CCE.notifications.email_digest", side_effect=OSError("private")),
        patch("CCE.notifications.webhook") as hook,
    ):
        result = runner.invoke(args=args)
        assert (
            result.exit_code == 1
            and "private" not in result.output
            and "slack sent" in result.output
        )
        assert runner.invoke(args=args).output.count("skipped") == 2
        hook.assert_called_once()
    with app.app_context():
        row = Delivery.query.filter_by(channel="email").one()
        row.updated -= timedelta(minutes=11)
        db.session.commit()
    with patch("CCE.notifications.email_digest") as mail:
        assert "email sent" in runner.invoke(args=args).output
        mail.assert_called_once()
    with app.app_context():
        assert claim(today(), "slack") is None
        assert claim(today(), "teams") == 1
        assert claim(today(), "teams") is None


def test_destinations_and_no_events(app, monkeypatch):
    assert app.test_cli_runner().invoke(args=["notify", "--send"]).exit_code != 0
    with app.app_context():
        assert digest(today()) is None
    with patch("CCE.notifications.HTTPSConnection") as https:
        for url in [
            "http://hooks.slack.com/services/demo",
            "https://hooks.slack.com.example.invalid/services/test",
            "https://user@hooks.slack.com/services/test",
        ]:
            monkeypatch.setenv("CCE_SLACK_WEBHOOK", url)
            with pytest.raises(ValueError):
                webhook("slack", "demo")
        https.assert_not_called()


def test_kst_trend_and_daily_digest(app, registered):
    with app.test_request_context():
        g.review_all = True
        day = date(2026, 1, 1)
        hour = datetime(2025, 12, 31, 15)
        finding = Finding(
            asset_id=1, checklist_id=1, item_id="U-01", last_weak=hour, due=day
        )
        db.session.add(finding)
        for action, offset, level in [
            ("recurred", -1, None),
            ("detected", 0, None),
            ("assign", 1, "high"),
            ("assign", 2, None),
            ("close", 3, "low"),
        ]:
            db.session.add(
                FindingEvent(
                    finding=finding,
                    created=hour + timedelta(seconds=offset),
                    action=action,
                    actor="admin",
                    severity=level,
                )
            )
        db.session.commit()
        rows = monthly_trend(day)
        assert len(rows) == 6 and rows[-2]["recurred"] == 1
        assert rows[-1] == {
            "month": "2026-01",
            "detected": 1,
            "high": 1,
            "unknown": 1,
            "close": 1,
            "recurred": 0,
        }
        assert "오늘 기한 1건 · 기한 초과 0건 · 전일 재발 1건" in digest(day)
        g.review_all = False
        g.user = db.session.get(Users, "alice")
        assert monthly_trend(day)[-1]["high"] == 0


def test_starttls_required_before_login(monkeypatch):
    for name, value in {
        "SMTP_HOST": "smtp.example.invalid",
        "SMTP_USER": "sender",
        "SMTP_PASSWORD": secrets.token_urlsafe(24),
        "SMTP_MODE": "starttls",
        "MAIL_FROM": "sender@example.invalid",
        "MAIL_TO": "team@example.invalid",
    }.items():
        monkeypatch.setenv("CCE_" + name, value)
    with patch("CCE.notifications.smtplib.SMTP") as smtp:
        instance = smtp.return_value.__enter__.return_value
        instance.starttls.side_effect = OSError()
        with pytest.raises(OSError):
            email_digest("demo")
        instance.login.assert_not_called()
        instance.send_message.assert_not_called()
        assert smtp.call_args.args[1] == 587
        instance.starttls.side_effect = None
        email_digest("demo")
        instance.send_message.assert_called_once()


def test_three_attempt_limit_and_stale_claim(app):
    with app.app_context():
        for attempt in range(1, 4):
            assert claim(today(), "teams") == attempt
            row = db.session.get(Delivery, (today(), "teams"))
            row.updated -= timedelta(minutes=11)
            db.session.commit()
        assert claim(today(), "teams") is None


def test_agent_storage_failure_can_retry(app, client, registered):
    with patch("CCE.upload_processors.NamedTemporaryFile", side_effect=OSError()):
        assert submit(client, registered).status_code == 503
    with app.app_context():
        assert AgentSchedule.query.one().last_checked is None
        assert UploadFile.query.count() == 1
    assert submit(client, registered).status_code == 201
