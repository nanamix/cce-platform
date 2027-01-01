"""Distribution boundaries use synthetic paths and never connect to an external DB."""

import secrets
from unittest.mock import patch

import pytest

from CCE.tenants import prefix
from scripts.check_git_data import classify
from scripts.package_desktop import stage_resources
from wsgi import check_server_storage, production_app


def test_server_rejects_desktop_before_connect(tmp_path, monkeypatch):
    monkeypatch.setenv("CCE_DATA_DIR", str(tmp_path))
    (tmp_path / "keys.enc").touch()
    with (
        patch("wsgi.create_app") as connect,
        pytest.raises(RuntimeError, match="Desktop"),
    ):
        production_app()
    connect.assert_not_called()


@pytest.mark.parametrize("scope", [None, "sample.ops"])
@pytest.mark.parametrize("family", ["PG", "MYSQL", "AURORA"])
def test_managed_storage(scope, family, tmp_path, monkeypatch):
    monkeypatch.setenv("CCE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CCE_SERVER_PROFILE", "managed")
    base = prefix(scope) if scope else "CCE_"
    if scope:
        monkeypatch.setenv("CCE_PG_HOST", "other.invalid")
    for name in ["AUDIT_KEY", "REPORT_KEY"]:
        with pytest.raises(RuntimeError, match="감사 키"):
            check_server_storage(scope)
        monkeypatch.setenv(base + name, secrets.token_urlsafe(32))
    with pytest.raises(RuntimeError, match="외부 DB"):
        check_server_storage(scope)
    monkeypatch.setenv(base + family + "_HOST", "db.invalid")
    monkeypatch.setenv(base + family + "_SSLMODE", "disable")
    with pytest.raises(RuntimeError, match="verify-full"):
        check_server_storage(scope)
    monkeypatch.setenv(base + family + "_SSLMODE", "verify-full")
    check_server_storage(scope)
    other = "MYSQL" if family == "PG" else "PG"
    monkeypatch.setenv(base + other + "_HOST", "second.invalid")
    with pytest.raises(RuntimeError, match="외부 DB"):
        check_server_storage(scope)


def test_unknown_profile_stops_startup(monkeypatch):
    monkeypatch.setenv("CCE_SERVER_PROFILE", "typo")
    with pytest.raises(RuntimeError, match="CCE_SERVER_PROFILE"):
        production_app()


def test_public_index_guard():
    for name in [
        "Private/config.yaml",
        "deploy-private/env/dev.yml",
        "data/keys.enc",
        "prod.tfvars",
        "prod.tfvars.json",
        "state.tfbackend",
        "a.tfstate.backup",
        "output.tfplan",
        ".terraform/providers/aws",
        "sample.ops.json",
        "metrics.prom",
    ]:
        assert classify(name), name
    assert not classify("infra/aws/ecs-reuse.tfvars.example")


def test_bundle_uses_only_approved_tracked_resources(tmp_path):
    root = tmp_path / "repo"
    folder = root / "templates"
    folder.mkdir(parents=True)
    (folder / "login.html").write_text("login")
    (folder / "local.html").write_text("local")
    with patch(
        "scripts.package_desktop.subprocess.check_output",
        return_value=b"templates/login.html\0",
    ):
        stage = stage_resources(tmp_path / "build", root)
    assert (stage / "templates/login.html").read_text() == "login"
    assert not (stage / "templates/local.html").exists()
    with (
        patch(
            "scripts.package_desktop.subprocess.check_output",
            return_value=b"static/export.csv\0",
        ),
        pytest.raises(ValueError, match="Unsupported"),
    ):
        stage_resources(tmp_path / "other", root)
