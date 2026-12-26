from datetime import timedelta
from unittest.mock import patch

import pytest
from sqlalchemy.exc import SQLAlchemyError

from CCE.cve_alerts import next_batch
from CCE.models import CVE, CVEAlert, CVESync, db
from CCE.remediation import now_utc

from .support import login
from .test_cve import NAME, NOW, entry, page, run_sync


def critical(name=NAME, **values):
    item = entry(name, **values)
    item["cve"]["metrics"]["cvssMetricV31"][0]["cvssData"].update(
        baseSeverity="CRITICAL", baseScore=9.5
    )
    return item


def notify(app, *args):
    return app.test_cli_runner().invoke(args=["cve-notify", *args])


@pytest.fixture
def queued(app):
    assert run_sync(app, page(entry()))[0].exit_code == 0
    assert (
        run_sync(
            app,
            page(critical(lastModified="2026-01-10T13:00:00")),
            now=NOW + timedelta(hours=2),
        )[0].exit_code
        == 0
    )


def test_baseline_backfill_and_new(app):
    assert run_sync(app, page(critical()))[0].exit_code == 0
    assert NAME not in notify(app).output
    later = NOW + timedelta(hours=3)
    result, _ = run_sync(
        app,
        page(
            critical("CVE-2026-00002", lastModified="2026-01-10T14:30:00"),
            critical("CVE-2026-00003", lastModified="2026-01-09T14:30:00"),
            critical(lastModified="2026-01-10T14:00:00"),
        ),
        now=later,
        args=["--since", "2026-01-01"],
    )
    assert result.exit_code == 0
    with app.app_context():
        rows = CVEAlert.query.all()
        assert len(rows) == 4 and {r.cve_id for r in rows} == {"CVE-2026-00002"}


def test_explicit_delivery_and_duplicate_suppression(app, queued, client):
    with (
        patch("CCE.notifications.webhook") as hook,
        patch("CCE.notifications.email_digest") as mail,
    ):
        preview = notify(app, "--channel", "slack")
        assert NAME in preview.output
        assert notify(app, "--send").exit_code != 0
        assert notify(app, "--every-minutes", "5").exit_code != 0
        mail.assert_not_called()
        hook.assert_not_called()
        flags = ["--send"]
        for name in ["slack", "discord", "teams", "email", "slack"]:
            flags += ["--channel", name]
        result = notify(app, *flags)
        assert result.exit_code == 0 and "slack sent" in result.output
        assert notify(app, *flags).output.count("skipped") == 4
        assert hook.call_count == 3 and mail.call_count == 1
        assert mail.call_args.kwargs["subject"] == "CCE 신규 긴급 CVE 알림"
        assert hook.call_args.args[1] == f"CCE · 신규 긴급 CVE 1건\n{NAME}"
    with app.app_context():
        assert CVEAlert.query.filter_by(state="sent", attempts=1).count() == 4
    login(client, "admin")
    assert NAME in client.get("/schedules").text


def test_failed_alerts_beyond_recent_page(app, client):
    names = [f"CVE-2026-{i:05}" for i in range(1, 42)]
    assert run_sync(app, page(*(critical(name) for name in names)))[0].exit_code == 0
    with app.app_context():
        for index, name in enumerate(reversed(names)):
            sent = index < 20
            db.session.add(
                CVEAlert(
                    cve_id=name,
                    channel="slack",
                    revision=NOW,
                    state="sent" if sent else "failed",
                    attempts=1,
                    updated=NOW if sent else NOW - timedelta(hours=1),
                )
            )
        db.session.commit()
    login(client, "admin")
    recent = client.get("/schedules").text
    assert names[0] not in recent and names[21] in recent
    assert "/schedules?alert=failed" in recent and "/schedules?page=2" in recent
    first = client.get("/schedules?alert=failed").text
    assert "긴급 CVE 알림 전송 실패 · 21건" in first
    assert names[0] in first and names[19] in first
    assert names[20] not in first and names[21] not in first
    assert "/schedules?alert=failed&amp;page=2" in first
    last = client.get("/schedules?alert=failed&page=2").text
    assert names[20] in last and names[19] not in last and names[21] not in last
    assert "/schedules?alert=failed&amp;page=1" in last
    assert 'data-url="/schedules"' in last
    for query in ("alert=invalid", "page=0", "page=oops"):
        assert client.get("/schedules?" + query).status_code == 400
    assert "/schedules?alert=failed" in client.get("/dashboard").text


def test_failed_alerts_require_review_access(client):
    login(client)
    assert client.get("/schedules?alert=failed").status_code == 403


def test_partial_failure_retry_and_max_attempts(app, queued):
    args = ("--send", "--channel", "slack", "--channel", "email")
    with (
        patch("CCE.notifications.webhook") as hook,
        patch("CCE.notifications.email_digest", side_effect=OSError("private")) as mail,
    ):
        for i in range(3):
            result = notify(app, *args)
            assert result.exit_code != 0 and "private" not in result.output
            assert "email skipped" in notify(app, *args).output
            with app.app_context():
                row = CVEAlert.query.filter_by(channel="email").one()
                assert row.state == "failed" and row.attempts == i + 1
                row.updated -= timedelta(minutes=11)
                db.session.commit()
        assert "email skipped" in notify(app, *args).output
        assert hook.call_count == 1 and mail.call_count == 3


def test_withdrawn_alert_and_no_duplicate_on_same_revision(app, queued):
    assert (
        run_sync(
            app,
            page(entry(vulnStatus="Rejected", lastModified="2026-01-10T13:00:00")),
            now=NOW + timedelta(hours=3),
        )[0].exit_code
        == 0
    )
    with app.app_context():
        assert CVEAlert.query.filter_by(state="withdrawn").count() == 4
    assert (
        run_sync(
            app,
            page(critical(lastModified="2026-01-10T13:00:00")),
            now=NOW + timedelta(hours=4),
        )[0].exit_code
        == 0
    )
    assert NAME not in notify(app).output
    assert (
        run_sync(
            app,
            page(entry(lastModified="2026-01-10T16:05:00")),
            now=NOW + timedelta(hours=5),
        )[0].exit_code
        == 0
    )
    assert (
        run_sync(
            app,
            page(critical(lastModified="2026-01-10T17:05:00")),
            now=NOW + timedelta(hours=6),
        )[0].exit_code
        == 0
    )
    assert NAME in notify(app).output


def test_queue_and_sync_are_atomic(app):
    assert run_sync(app, page(entry()))[0].exit_code == 0
    with patch("CCE.cve.queue_changes", side_effect=SQLAlchemyError):
        assert (
            run_sync(app, page(critical()), now=NOW + timedelta(hours=1))[0].exit_code
            != 0
        )
    with app.app_context():
        assert db.session.get(CVE, NAME).severity == "high"
        assert db.session.get(CVESync, "nvd").through == NOW
        assert not CVEAlert.query.count()


def test_lease_and_late_completion(app, queued):
    def retry(*args):
        assert next_batch("slack", True) == []
        item = CVEAlert.query.filter_by(channel="slack").one()
        item.updated = now_utc() - timedelta(minutes=11)
        db.session.commit()
        assert next_batch("slack", True)[0][2] == 2

    with patch("CCE.notifications.webhook", side_effect=retry):
        result = notify(app, "--send", "--channel", "slack")
        assert result.exit_code == 0
    with app.app_context():
        item = CVEAlert.query.filter_by(channel="slack").one()
        assert item.attempts == 2 and item.state == "sending"
