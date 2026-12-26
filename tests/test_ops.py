import json
import os
import secrets
import subprocess
from datetime import timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import event

from CCE.models import AuditEvent, CVEAlert, CVESync, Finding, PatchRequest, db
from CCE.remediation import now_utc, today

from .support import login
from .test_insights import auth_header, seed

EXPORT = "/dashboard/ops.prom"


@pytest.mark.parametrize("user", ["alice", "reader", "writer"])
def test_no_export_for_non_admin(app, client, user):
    seed(app)
    assert client.post(EXPORT).status_code == 302
    csrf = login(client, user)
    assert EXPORT not in client.get("/dashboard").text
    assert client.post(EXPORT, data={"csrf_token": csrf}).status_code == 403


def test_ops_channels(app, client):
    seed(app)
    value = secrets.token_urlsafe(32)
    app.config["METRICS_TOKEN"] = value
    with app.app_context():
        day = today()
        now = now_utc()
        yesterday = day - timedelta(days=1)
        row = db.session.get(Finding, 1)
        row.sla_due = yesterday
        row.due = day
        row.severity = "critical"
        row = db.session.get(Finding, 2)
        row.sla_due = day
        row.due = day
        row.state = "exception"
        row.exception_until = yesterday
        for n, (state, offset) in enumerate(
            [("closed", -1), ("exception", -1), ("new", 7), ("new", 8), ("new", None)]
        ):
            db.session.add(
                Finding(
                    # seed() assigns 1 and 2 explicitly, without advancing PostgreSQL's sequence.
                    # seed()는 ID 1과 2를 직접 지정하므로 PostgreSQL 시퀀스가 증가하지 않는다.
                    id=n + 3,
                    asset_id=1,
                    checklist_id=1,
                    item_id=f"V-{n}",
                    state=state,
                    last_weak=now,
                    exception_until=day if state == "exception" else None,
                    sla_due=day + timedelta(days=offset)
                    if offset is not None
                    else None,
                )
            )
        request = PatchRequest.query.one()
        request.deferred_until = yesterday
        db.session.add(
            CVEAlert(
                cve_id=request.cve_id,
                channel="email",
                revision=now,
                state="failed",
                attempts=1,
                updated=now,
            )
        )
        db.session.commit()
    csrf = login(client, "admin")
    assert EXPORT in client.get("/dashboard").text
    assert client.post(EXPORT).status_code == 400
    result = client.post(EXPORT, data={"csrf_token": csrf})
    assert result.status_code == 200
    assert result.headers["Cache-Control"] == "no-store"
    assert "attachment" in result.headers["Content-Disposition"]
    assert result.text.startswith("# CCE-OPS/1 ")
    for private in ("demo.invalid", "alice", "admin", "CVE-2099", "U-01", value):
        assert private not in result.text
    with app.app_context():
        assert AuditEvent.query.filter_by(action="ops_export", status=200).count() == 1
    lines = result.text.splitlines()[1:]
    measurements = dict(line.split() for line in lines if not line.startswith("#"))
    assert measurements == {
        "cce_findings_active": "5",
        "cce_findings_expired": "1",
        "cce_findings_critical": "1",
        "cce_findings_overdue": "0",
        "cce_findings_sla_overdue": "1",
        "cce_findings_sla_today": "1",
        "cce_findings_sla_week": "1",
        "cce_findings_sla_unset": "1",
        "cce_assets": "1",
        "cce_alerts_failed": "1",
        "cce_cves_critical": "1",
        "cce_patches_pending": "1",
        "cce_patches_expired": "1",
        "cce_patches_applied": "0",
        "cce_nvd_through_timestamp_seconds": "0",
    }
    cli = app.test_cli_runner().invoke(args=["ops-snapshot"])
    scrape = client.get("https://localhost/metrics", headers=auth_header(value))
    assert cli.exit_code == 0 and scrape.status_code == 200
    for output in (cli.output, scrape.text):
        assert output.splitlines()[1:] == lines
        assert (
            output.splitlines()[0].split()[-1]
            == result.text.splitlines()[0].split()[-1]
        )


def test_wrong_schema_rejected(app, client):
    csrf = login(client, "admin")
    value = secrets.token_urlsafe(32)
    app.config["METRICS_TOKEN"] = value
    with patch("CCE.insights.check_ready", return_value=False):
        assert app.test_cli_runner().invoke(args=["ops-snapshot"]).exit_code == 1
        assert client.post(EXPORT, data={"csrf_token": csrf}).status_code == 503
        assert (
            client.get(
                "https://localhost/metrics", headers=auth_header(value)
            ).status_code
            == 503
        )


def test_aggregate_query_count(app):
    queries = []

    def collect(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement.lower())

    with app.app_context():
        event.listen(db.engine, "before_cursor_execute", collect)
        try:
            assert app.test_cli_runner().invoke(args=["ops-snapshot"]).exit_code == 0
        finally:
            event.remove(db.engine, "before_cursor_execute", collect)
    for table in ("finding", "patch_request"):
        assert sum(f"from {table}" in q for q in queries) == 1


@pytest.mark.skipif(
    os.getenv("TEST_CCE_OPS") != "1", reason="requires cargo build --release"
)
def test_rust_consumes_flask_output(app, client, tmp_path):
    def check(body):
        return subprocess.run(
            ["target/release/cce-ops", "--check", "--format", "json", "-"],
            input=body,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    seed(app)
    csrf = login(client, "admin")
    blocked = check(client.post(EXPORT, data={"csrf_token": csrf}).text)
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["block"] == ["cce_nvd_through_timestamp_seconds"]
    with app.app_context():
        now = now_utc()
        db.session.add(CVESync(id="nvd", since=now, through=now, completed=now))
        db.session.commit()
    cli = app.test_cli_runner().invoke(args=["ops-snapshot"])
    assert cli.exit_code == 0
    healthy = check(cli.output)
    assert healthy.returncode == 0
    data = json.loads(healthy.stdout)
    assert data["metrics"]["cce_findings_sla_unset"] == 2
    assert "cce_findings_overdue" in data["review"] and not data["block"]
    assert check(cli.output + cli.output).returncode == 2
    output = tmp_path / "결과 파일.ops.html"
    cmd = ["target/release/cce-ops", "--format", "html", "-o", str(output), "-"]
    subprocess.run(cmd, input=cli.output, text=True, check=True, timeout=10)
    before = output.read_bytes()
    assert "SLA 미지정" in before.decode()
    assert output.stat().st_mode & 0o077 == 0
    duplicate = subprocess.run(
        cmd, input=cli.output, text=True, capture_output=True, timeout=10, check=False
    )
    assert duplicate.returncode == 2 and output.read_bytes() == before


@pytest.mark.skipif(
    os.getenv("TEST_CCE_OPS") != "1", reason="requires cargo build --release"
)
def test_rust_collects_https_metrics(app, tmp_path):
    from threading import Thread

    from werkzeug.serving import make_server, make_ssl_devcert

    seed(app)
    value = secrets.token_urlsafe(32)
    app.config["METRICS_TOKEN"] = value
    tls = make_ssl_devcert(str(tmp_path / "local"), host="localhost")
    with make_server("127.0.0.1", 0, app, ssl_context=tls) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def fetch(credential, trust):
            env = {
                "CCE_METRICS_URL": f"https://localhost:{server.server_port}/metrics",
                "CCE_METRICS_TOKEN": credential,
            }
            if trust:
                env["SSL_CERT_FILE"] = tls[0]
            result = subprocess.run(
                ["target/release/cce-ops", "collect", "ops"],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            assert credential not in result.stdout + result.stderr
            return result

        try:
            assert fetch(value, False).returncode == 2
            assert fetch(secrets.token_urlsafe(32), True).returncode == 2
            response = fetch(value, True)
            assert response.returncode == 0, response.stderr
            assert response.stdout.startswith("# CCE-OPS/1 ")
            assert "cce_findings_sla_unset 2" in response.stdout
        finally:
            server.shutdown()
            worker.join(timeout=5)
