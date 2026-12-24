import json
import secrets
from datetime import timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from werkzeug.test import Client
from werkzeug.wrappers import Response

from app import create_app
from CCE.models import (
    CVE,
    AuditEvent,
    Checklist,
    Finding,
    FindingEvent,
    InstalledRelease,
    PatchRequest,
    TenantBinding,
    UploadFile,
    Users,
    db,
)
from CCE.remediation import now_utc, today
from CCE.schema import upgrade_database
from CCE.security import audit_event
from CCE.tenants import prefix, registry
from wsgi import production_app

from .support import HASH, SAMPLE, login, token

HOSTS = {"acme.ops": "ops.example.org", "acme.dev": "dev.example.org"}


@pytest.fixture
def scopes(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    monkeypatch.setenv("CCE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CCE_TENANTS", json.dumps(HOSTS))
    for scope in HOSTS:
        for name in (
            "SECRET_KEY",
            "MFA_KEY",
            "REPORT_KEY",
            "AUDIT_KEY",
            "METRICS_TOKEN",
        ):
            monkeypatch.setenv(prefix(scope) + name, Fernet.generate_key().decode())
    return tmp_path


def provision(scope):
    app = create_app(tenant_id=scope, bootstrap=True)
    with app.app_context():
        upgrade_database()
        db.session.add(Users(id="alice", lv=1, passwd=HASH))
        db.session.add(
            UploadFile(hostname=scope + ".invalid", reg_name="alice", systems="linux")
        )
        db.session.commit()
        db.engine.dispose()
    return app


def test_router(scopes):
    ops, dev = (provision(scope) for scope in HOSTS)
    assert ops.config["UPLOAD_FOLDER"] != dev.config["UPLOAD_FOLDER"]
    router = production_app()
    client = Client(router, Response)
    assert (
        client.get("/", headers={"X-Forwarded-Host": HOSTS["acme.ops"]}).status_code
        == 404
    )
    assert client.get("/", headers={"Host": "ops.example.org:bad"}).status_code == 404
    urls = ["https://" + host for host in HOSTS.values()]
    for idx, scope in enumerate(HOSTS):
        url = urls[idx]
        if idx:
            old = client.get_cookie(
                ops.config["SESSION_COOKIE_NAME"], domain=HOSTS["acme.ops"]
            )
            client.set_cookie(
                dev.config["SESSION_COOKIE_NAME"], old.value, domain=HOSTS[scope]
            )
            assert client.get("/search", base_url=url).status_code == 302
        form = client.get("/login", base_url=url)
        assert scope in form.text
        reply = client.post(
            "/login",
            base_url=url,
            headers={"Referer": url + "/login"},
            data={"username": "alice", "password": SAMPLE, "csrf_token": token(form)},
        )
        assert reply.status_code == 302 and reply.location == "/"
        found = client.get("/search?q=invalid", base_url=url)
        assert scope + ".invalid" in found.text and found.text.count(".invalid") == 1
        assert client.get(
            "/metrics", base_url=url, headers=auth_header(ops.config["METRICS_TOKEN"])
        ).status_code == (401 if idx else 200)
    for app in router.apps.values():
        with app.app_context():
            db.engine.dispose()


def test_binding_and_cli(scopes, monkeypatch):
    with pytest.raises(ValueError, match="CCE_TENANT_ID"):
        create_app()
    app = provision("acme.ops")
    monkeypatch.setenv("CCE_TENANT_ID", "acme.ops")
    with create_app().app_context():
        assert db.session.get(TenantBinding, "scope").tenant == "acme.ops"
        db.session.remove()
        db.engine.dispose()
    with app.app_context():
        db.session.get(TenantBinding, "scope").tenant = "acme.dev"
        db.session.commit()
        with pytest.raises(ValueError, match="소속"):
            upgrade_database()
        db.engine.dispose()
    with pytest.raises(ValueError, match="소속"):
        create_app()


def test_scope_validation(scopes, monkeypatch):
    for value in [
        "{}",
        "[]",
        '{"acme.ops":"x","acme.ops":"y"}',
        '{"acme.ops":"x","acme.dev":"x"}',
        '{"../a":"x"}',
    ]:
        monkeypatch.setenv("CCE_TENANTS", value)
        with pytest.raises(ValueError):
            registry()
    monkeypatch.setenv("CCE_TENANTS", json.dumps(HOSTS))
    (scopes / "acme.ops").symlink_to(scopes)
    with pytest.raises(ValueError, match="심볼릭"):
        create_app(tenant_id="acme.ops")
    shared = secrets.token_hex(32)
    for scope in HOSTS:
        monkeypatch.setenv(prefix(scope) + "SECRET_KEY", shared)
    with pytest.raises(ValueError, match="독립"):
        registry()


def test_audit_permissions(client):
    csrf = login(client)
    assert client.get("/audit").status_code == 403
    assert client.post("/audit/export", data={"csrf_token": csrf}).status_code == 403


def test_audit_verification(app, client):
    app.config["AUDIT_KEY"] = secrets.token_hex(32)
    csrf = login(client, "admin")
    runner = app.test_cli_runner()
    with app.app_context():
        row = audit_event("test_action", 201, "=test")
        db.session.add(row)
        db.session.commit()
        assert row.mac
    assert runner.invoke(args=["audit-verify"]).exit_code == 0
    assert client.post("/audit/export").status_code == 400
    assert client.get("/audit?status=999").status_code == 400
    assert "일치" in client.get("/audit?action=test_action&status=201").text
    export = client.post("/audit/export?action=test_action", data={"csrf_token": csrf})
    assert export.status_code == 200 and export.mimetype == "text/csv"
    assert (
        "'=test" in export.text
        and '"valid"' in export.text
        and '"login"' not in export.text
    )
    with app.app_context():
        assert (
            AuditEvent.query.filter_by(action="audit_export", status=200).one().target
            == "rows=1"
        )
        AuditEvent.query.filter_by(action="test_action").one().status = 200
        db.session.commit()
    result = runner.invoke(args=["audit-verify"])
    assert result.exit_code == 1 and "invalid=1" in result.output
    assert "불일치" in client.get("/audit?action=test_action").text
    app.config["AUDIT_KEY"] = None
    assert "키 미설정" in client.get("/audit").text
    app.config["AUDIT_KEY"] = secrets.token_hex(32)
    assert "미서명" in client.get("/audit").text
    assert "unsigned=1" in runner.invoke(args=["audit-verify"]).output


def seed(app):
    with app.app_context():
        now = now_utc()
        code = "CVE-2099-0001"
        db.session.add_all(
            [
                CVE(
                    id=code,
                    modified=now,
                    published=now,
                    status="Analyzed",
                    severity="critical",
                ),
                Users(id="writer", lv=5, passwd=HASH),
                Users(id="reader", lv=7, passwd=HASH),
                Checklist(id=1, platform="linux", name="demo", version="1"),
                InstalledRelease(asset_id=1, product="demo/widget@1"),
            ]
        )
        UploadFile.query.one().hostname = "demo.invalid"
        db.session.flush()
        for idx, owner in enumerate(("alice", "admin"), 1):
            row = Finding(
                id=idx,
                asset_id=1,
                checklist_id=1,
                assignee=owner,
                last_weak=now,
                item_id=f"U-0{idx}",
                due=today() - timedelta(days=1),
            )
            db.session.add(FindingEvent(finding=row, actor=owner, action="detected"))
        db.session.add(
            PatchRequest(
                cve_id=code,
                asset_id=1,
                requester="admin",
                state="pending",
                updated=now,
                reviewed_revision=now,
                active=True,
            )
        )
        db.session.commit()


@pytest.mark.parametrize("user", ["alice", "writer", "reader", "admin"])
def test_search(app, client, user):
    seed(app)
    assert client.get("/search").status_code == 302
    login(client, user)
    review = user in ("reader", "admin")
    demo = client.get("/search?q=DEMO").text
    assert ("demo.invalid" in demo) == review
    assert ("demo/widget" in demo) == (user in ("admin", "writer"))
    assert "demo.invalid" not in client.get("/search?q=%25").text
    assert client.get("/search?q=" + "a" * 101).status_code == 400
    found = client.get("/search?q=detected").text
    assert ("U-02" in found) == review
    assert ("U-01" in found) == (user != "writer")
    cves = client.get("/search?q=cve-2099").text
    assert "CVE-2099-0001" in cves
    assert ("승인 대기" in cves) == review


def auth_header(value):
    return {"Authorization": " ".join(("Bearer", value))}


def test_monitoring(app, client):
    seed(app)
    login(client, "admin")
    assert client.get("/metrics").status_code == 404
    value = secrets.token_urlsafe(32)
    app.config["METRICS_TOKEN"] = value
    assert client.get("/metrics", headers=auth_header(value)).status_code == 400
    url = "https://localhost/metrics"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=auth_header("invalid")).status_code == 401
    response = client.get(url, headers=auth_header(value))
    assert (
        response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    )
    assert "version=0.0.4" in response.content_type
    assert "cce_findings_overdue 2\n" in response.text
    assert "cce_patches_pending 1\n" in response.text
    assert "cce_cves_critical 1\n" in response.text
    assert "demo" not in response.text and "alice" not in response.text
    dashboard = json.loads(Path("monitoring/grafana.json").read_text())
    expressions = {
        panel["targets"][0]["expr"].split()[0] for panel in dashboard["panels"]
    }
    assert expressions == {
        line.split()[0]
        for line in response.text.splitlines()
        if not line.startswith("#")
    }
    with app.app_context():
        assert not AuditEvent.query.filter_by(action="metrics").count()


def test_upgrade_keeps_legacy_events_unsigned(app):
    from alembic import command
    from alembic.config import Config

    from CCE.schema import MIGRATIONS

    with app.app_context():
        db.session.add(audit_event("legacy", 200))
        db.session.commit()
        config = Config()
        config.set_main_option("script_location", MIGRATIONS)
        with db.engine.begin() as conn:
            config.attributes["connection"] = conn
            command.downgrade(config, "0013")
        app.config["AUDIT_KEY"] = secrets.token_hex(32)
        upgrade_database()
        db.session.add(audit_event("current", 200))
        db.session.commit()
        assert AuditEvent.query.filter_by(action="legacy").one().mac is None
        assert AuditEvent.query.filter_by(action="current").one().mac
        assert not TenantBinding.query.count()


def test_single_cli_rejects_bound_database(scopes, monkeypatch):
    app = provision("acme.ops")
    monkeypatch.delenv("CCE_TENANTS")
    monkeypatch.setenv("CCE_DATA_DIR", str(scopes / "acme.ops"))
    monkeypatch.setenv("CCE_REPORT_KEY", app.config["REPORT_KEY"])
    with pytest.raises(ValueError, match="소속"):
        create_app()


def test_binding_checked_on_backup_and_reinit(app):
    from CCE.transfer import check_source, raw_tables

    with app.app_context():
        app.config["TENANT_ID"] = "acme.ops"
        with pytest.raises(ValueError, match="소속"):
            upgrade_database()
        with db.engine.connect() as conn, pytest.raises(ValueError, match="소속"):
            check_source(conn, raw_tables())
        assert not TenantBinding.query.count()


def test_metrics_and_audit_need_independent_keys(tmp_path):
    key = secrets.token_hex(32)
    with pytest.raises(ValueError, match="독립"):
        create_app(
            {
                "UPLOAD_FOLDER": str(tmp_path),
                "AUDIT_KEY": key,
                "METRICS_TOKEN": key,
                "REPORT_KEY": Fernet.generate_key(),
            }
        )
