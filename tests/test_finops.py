"""Test legacy CLI forwarding and the Rust snapshot boundary without cloud access.

클라우드 접속 없이 기존 CLI의 인수 전달과 Rust 스냅샷 호환성을 검증한다."""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from CCE import ecs_finops, gcp_finops

BINARY = Path(__file__).resolve().parents[1] / "target/release/cce-ops"
RELEASE = pytest.mark.skipif(
    os.getenv("TEST_CCE_OPS") != "1", reason="requires cargo build --release"
)


@pytest.mark.parametrize(
    ("command", "args", "expected"),
    [
        (ecs_finops.main, "", "ecs --cost-scope usage-only"),
        (ecs_finops.main, "--cost-scope regional", "ecs --cost-scope regional"),
        (
            ecs_finops.main,
            "--cost-scope tag --optimizer --savings-plans --target-coverage 90",
            "ecs --cost-scope tag --optimizer --savings-plans --target-coverage 90",
        ),
        (gcp_finops.main, "cloud-run", "cloud-run"),
        (gcp_finops.main, "gke", "gke"),
        (gcp_finops.main, "cloud-run --billing", "cloud-run --billing"),
        (gcp_finops.main, "gke --billing", "gke --billing"),
    ],
)
def test_compatibility_args(monkeypatch, command, args, expected):
    binary = "/opt/CCE Ops/cce-ops"
    monkeypatch.delenv("TEST_CCE_OPS", raising=False)
    monkeypatch.setenv("CCE_OPS_BIN", binary)
    with patch("CCE.finops.os.execv") as execute:
        result = CliRunner().invoke(command, args.split())
    assert result.exit_code == 0, result.exception
    execute.assert_called_once_with(
        binary, [binary, "collect", *expected.split(), "--format", "snapshot"]
    )


@pytest.mark.parametrize(
    ("command", "args"),
    [
        (ecs_finops.main, "--cost-scope unbounded"),
        (ecs_finops.main, "--target-coverage 90"),
        (ecs_finops.main, "--savings-plans --target-coverage 0"),
        (ecs_finops.main, "--savings-plans --target-coverage 101"),
        (gcp_finops.main, "ecs"),
        (gcp_finops.main, "gke --output report"),
    ],
)
def test_invalid_options_never_execute(command, args):
    with patch("CCE.finops.os.execv") as execute:
        result = CliRunner().invoke(command, args.split())
    assert result.exit_code == 2
    execute.assert_not_called()


def test_binary_resolution(monkeypatch):
    monkeypatch.delenv("TEST_CCE_OPS", raising=False)
    binary = "/opt/bin/cce-ops"
    with (
        patch("CCE.finops.shutil.which", return_value=binary) as which,
        patch("CCE.finops.os.execv", side_effect=PermissionError(binary)) as execute,
    ):
        result = CliRunner().invoke(ecs_finops.main)
        which.assert_called_once_with("cce-ops")
        assert result.exit_code == 1 and binary not in result.output
        assert execute.call_count == 1
        monkeypatch.setenv("CCE_OPS_BIN", "./cce-ops")
        result = CliRunner().invoke(ecs_finops.main)
        assert result.exit_code == 1 and "CCE_OPS_BIN" in result.output
        assert execute.call_count == 1


@RELEASE
@pytest.mark.parametrize(
    ("module", "args", "key"),
    [
        ("ecs_finops", [], "CCE_ECS_CLUSTER"),
        ("ecs_finops", ["--cost-scope", "tag"], "CCE_ECS_TAG_KEY"),
        ("gcp_finops", ["cloud-run", "--billing"], "CCE_GCP_BILLING_TABLE"),
        ("gcp_finops", ["gke", "--billing"], "CCE_GCP_BILLING_TABLE"),
    ],
)
def test_rust_rejects_settings_before_authentication(module, args, key):
    # Invalid input must fail before any credentials or API calls are needed.
    # 잘못된 설정은 인증이나 API 호출 전에 차단해야 한다.
    env = {
        "TEST_CCE_OPS": "1",
        "CCE_OPS_BIN": "./unused",
        "CCE_GCP_PROJECT": "test-project",
        "CCE_GCP_LOCATION": "asia-northeast3",
        "CCE_GCP_SERVICE": "example-service",
        "CCE_GCP_CLUSTER": "example-cluster",
        "CCE_GCP_NAMESPACE": "example-namespace",
        key: "invalid\nprivate",
    }
    result = subprocess.run(
        [sys.executable, "-m", f"CCE.{module}", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 2 and not result.stdout
    assert key in result.stderr and "private" not in result.stderr


@RELEASE
@pytest.mark.parametrize(
    ("platform", "scope"),
    [("ecs", "tag"), ("cloud-run", "service"), ("gke", "namespace")],
)
def test_rust_preserves_snapshot_scope_and_missing_days(platform, scope):
    if platform == "ecs":
        snapshot = json.loads(Path("rust/demo/ecs.json").read_text(encoding="utf-8"))
        snapshot["cost"]["daily_micro"][0] = None
    else:
        snapshot = {
            "schema": "cce-finops/1",
            "platform": platform,
            "scope": scope,
            "end_exclusive": "2026-12-20",
            "cost": {
                "currency": "KRW",
                "estimated": True,
                "daily_micro": [12000000] * 14,
            },
        }
    result = subprocess.run(
        [BINARY, "--finops", "--format", "json", "-"],
        text=True,
        input=json.dumps(snapshot),
        capture_output=True,
        check=True,
        timeout=10,
    )
    report = json.loads(result.stdout)
    assert report["snapshot"]["platform"] == platform
    assert report["snapshot"]["scope"] == scope
    if platform == "ecs":
        assert report["delta_micro"] is None
        assert report["snapshot"]["savings_plans"] == snapshot["savings_plans"]
    else:
        assert report["current_micro"] == 84000000 and report["delta_micro"] == 0
