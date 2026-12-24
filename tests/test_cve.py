from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy.exc import SQLAlchemyError

from CCE.cve import changes, fetch, normalize
from CCE.models import CVE, CVESync, db

from .support import login

NOW = datetime(2026, 1, 10, 12)
NAME = "CVE-2026-00001"


def entry(name=NAME, **kwargs):
    obj = {
        "id": name,
        "vulnStatus": "Analyzed",
        "published": "2026-01-09T01:00:00.000",
        "lastModified": "2026-01-10T11:30:00.123Z",
        "cisaExploitAdd": "2026-01-10",
        "metrics": {
            "cvssMetricV31": [
                {
                    "type": "Primary",
                    "cvssData": {
                        "baseScore": 7.5,
                        "baseSeverity": "HIGH",
                        "version": "3.1",
                    },
                }
            ]
        },
    }
    obj.update(kwargs)
    return {"cve": obj}


def page(*items, offset=0, total=None):
    return {
        "vulnerabilities": list(items),
        "totalResults": len(items) if total is None else total,
        "startIndex": offset,
    }


def run_sync(app, *pages, now=NOW, args=()):
    with (
        patch("CCE.cve.now_utc", return_value=now),
        patch("CCE.cve.fetch", side_effect=pages) as remote,
        patch("CCE.cve.time.sleep"),
    ):
        result = app.test_cli_runner().invoke(args=["cve-sync", *args])
    return result, remote


def test_catalog_sync_and_filter(app, client):
    assert client.get("/cves").status_code == 302
    login(client)
    assert "CVE 정보" in client.get("/").text
    assert "아직 동기화" in client.get("/cves").text
    other = entry("CVE-2026-00002", metrics={}, cisaExploitAdd=None)
    result, remote = run_sync(
        app, page(entry(), total=2), page(other, offset=1, total=2)
    )
    assert result.exit_code == 0 and "added=2" in result.output
    assert remote.call_args_list[0].args == (NOW - timedelta(days=30), NOW, 0)
    assert remote.call_args_list[1].args[-1] == 1
    body = client.get("/cves?severity=high&kev=1").text
    assert NAME in body and "7.5" in body and "CVE-2026-00002" not in body
    assert NAME in client.get("/cves?id=" + NAME.lower()).text
    assert NAME not in client.get("/cves?severity=unknown").text
    assert client.get("/cves?severity=bad").status_code == 400
    assert client.get("/cves?id=bad").status_code == 400
    assert client.post("/cves").status_code in (400, 405)
    with app.app_context():
        item = db.session.get(CVE, NAME)
        assert item.kev == date(2026, 1, 10)
        assert item.modified.microsecond == 123000
        assert db.session.get(CVESync, "nvd").through == NOW


def test_incremental_rejection_and_idempotency(app):
    assert run_sync(app, page(entry()))[0].exit_code == 0
    later = NOW + timedelta(hours=2)
    result, remote = run_sync(app, page(entry()), now=later)
    assert "added=0 updated=0" in result.output
    assert remote.call_args.args[0] == NOW - timedelta(hours=2)
    result, _ = run_sync(
        app,
        page(entry(vulnStatus="Rejected", lastModified="2026-01-10T15:00:00")),
        now=later + timedelta(hours=2),
    )
    assert "added=0 updated=1" in result.output
    with app.app_context():
        item = db.session.get(CVE, NAME)
        assert item.severity == "rejected"
        assert item.score is item.kev is item.cvss is None
        assert CVE.query.count() == 1


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError("private message"),
        page(entry("CVE-2026-00002"), offset=1, total=3),
        page(entry(), offset=1, total=2),
        page(offset=1, total=2),
        page(entry("invalid"), offset=1, total=2),
        page(
            entry("CVE-2026-00002", lastModified="2099-01-01T00:00:00"),
            offset=1,
            total=2,
        ),
    ],
)
def test_failed_download_never_advances(app, failure):
    assert run_sync(app, page(entry()))[0].exit_code == 0
    result, _ = run_sync(
        app,
        page(entry(vulnStatus="Rejected"), total=2),
        failure,
        now=NOW + timedelta(hours=1),
    )
    assert result.exit_code != 0 and "private message" not in result.output
    with app.app_context():
        assert db.session.get(CVE, NAME).severity == "high"
        assert db.session.get(CVESync, "nvd").through == NOW


def test_failed_commit_and_concurrent_run(app):
    with patch.object(db.session, "commit", side_effect=SQLAlchemyError):
        assert run_sync(app, page(entry()))[0].exit_code != 0
    with patch("CCE.cve.checkpoint", side_effect=[None, (NOW, NOW)]):
        result, _ = run_sync(app, page(entry()))
        assert "다른 동기화" in result.output
    with app.app_context():
        assert not db.session.get(CVESync, "nvd")
        assert CVE.query.count() == 0


def test_backfill_windows_and_empty_page(app):
    result, remote = run_sync(app, page(), page(), args=["--since", "2025-08-01"])
    assert result.exit_code == 0
    first, second = remote.call_args_list
    assert first.args[1] - first.args[0] == timedelta(days=119)
    assert second.args[0] == first.args[1] and second.args[1] == NOW
    with app.app_context():
        assert db.session.get(CVESync, "nvd").since == datetime(2025, 8, 1)
    assert run_sync(app, args=["--every-hours", "1"])[0].exit_code != 0


def test_cvss_preference_and_validation():
    value = entry()
    value["cve"]["metrics"]["cvssMetricV40"] = [
        {
            "type": "Secondary",
            "cvssData": {"baseScore": 0, "version": "4.0", "baseSeverity": "NONE"},
        },
        {
            "type": "Primary",
            "cvssData": {
                "baseScore": 9.7,
                "version": "4.0",
                "baseSeverity": "CRITICAL",
            },
        },
    ]
    row = normalize(value)
    assert row["score"] == 97 and row["severity"] == "critical"
    value["cve"]["metrics"]["cvssMetricV40"][1]["cvssData"]["baseScore"] = 20
    with pytest.raises(ValueError):
        normalize(value)


def test_headers_rate_and_limits(monkeypatch):
    from cryptography.fernet import Fernet

    key = Fernet.generate_key().decode()
    monkeypatch.setenv("CCE_NVD_API_KEY", key)
    with patch("CCE.cve.HTTPSConnection") as factory:
        conn = factory.return_value
        response = conn.getresponse.return_value
        response.status = 429
        import click

        with pytest.raises(click.ClickException, match="429"):
            fetch(NOW, NOW, 0)
        assert factory.call_args.args[0] == "services.nvd.nist.gov"
        assert key not in conn.request.call_args.args[1]
        assert conn.request.call_args.kwargs["headers"]["apiKey"] == key
        conn.close.assert_called_once()
        response.status = 200
        response.read.return_value = b"oversized"
        with patch("CCE.cve.LIMIT", 3), pytest.raises(ValueError):
            fetch(NOW, NOW, 0)
    with (
        patch("CCE.cve.fetch", side_effect=[page(), page()]),
        patch("CCE.cve.time.sleep") as sleep,
    ):
        assert list(changes(NOW - timedelta(days=120), NOW)) == []
        sleep.assert_called_once_with(6)


def test_periodic_uses_checkpoint_after_first_sync(app):
    later = NOW + timedelta(hours=6)
    with (
        patch("CCE.cve.now_utc", side_effect=[NOW, NOW, later, later]),
        patch("CCE.cve.fetch", return_value=page()) as remote,
        patch("CCE.cve.time.sleep", side_effect=[None, KeyboardInterrupt]) as sleep,
    ):
        app.test_cli_runner().invoke(
            args=["cve-sync", "--since", "2025-12-01", "--every-hours", "6"]
        )
    assert remote.call_count == sleep.call_count == 2
    assert remote.call_args_list[0].args[0] == datetime(2025, 12, 1)
    assert remote.call_args_list[1].args[0] == NOW - timedelta(hours=2)
    sleep.assert_called_with(21600)


def test_catalog_stale_and_pagination(app, client):
    items = [entry(f"CVE-2026-{i:05d}") for i in range(1, 32)]
    assert run_sync(app, page(*items))[0].exit_code == 0
    login(client)
    with patch("CCE.cve.now_utc", return_value=NOW + timedelta(days=2)):
        view = client.get("/cves?kev=1&severity=high&page=2")
        assert "24시간 이상" in view.text
        assert "CVE-2026-00031" in view.text and NAME not in view.text
        assert "severity=high" in view.text and "kev=1" in view.text
    assert client.get("/cves?page=abc").status_code == 400
