"""Check the Flask adapter without touching cloud credentials.

클라우드 자격증명에 접근하지 않고 Flask 연동을 검증한다."""

import json
import os
import subprocess
from unittest.mock import Mock, patch

import click
import pytest

from CCE import securityhub
from CCE.models import CVESync, db
from CCE.remediation import now_utc

from .support import login

ACCOUNT = "123456789012"
REGION = "ap-northeast-2"
ARGS = ["ops-snapshot", "--security-hub"]


def result(**counts):
    return {
        "cce_" + name: counts.get(name.removeprefix("securityhub_"), 0)
        for name in securityhub.METRICS
    }


@pytest.fixture
def collector(monkeypatch):
    monkeypatch.setenv("CCE_OPS_BIN", "/opt/cce-ops")
    monkeypatch.setenv("CCE_SECURITY_HUB_ACCOUNT_ID", ACCOUNT)
    monkeypatch.setenv("CCE_SECURITY_HUB_REGION", REGION)
    command = Mock()
    command.return_value.stdout = json.dumps(
        result(open=18, critical=3, high=4, unclassified=3)
    ).encode()
    return command


def test_securityhub_aggregate(app, collector, monkeypatch):
    monkeypatch.setenv("CCE_REPORT_KEY", "must-not-forward")
    with patch("CCE.securityhub.subprocess.run", collector):
        response = app.test_cli_runner().invoke(args=ARGS)
    assert response.exit_code == 0, response.exception
    assert collector.call_args.args[0] == ["/opt/cce-ops", "collect", "security-hub"]
    env = collector.call_args.kwargs["env"]
    assert {k for k in env if k.startswith("CCE_")} == {
        "CCE_SECURITY_HUB_ACCOUNT_ID",
        "CCE_SECURITY_HUB_REGION",
    }
    assert response.output.startswith("# CCE-OPS/2 ")
    assert ACCOUNT not in response.output and REGION not in response.output
    for key, count in json.loads(collector.return_value.stdout).items():
        assert f"{key} {count}\n" in response.output


def test_no_implicit_aws(app, client, collector):
    with patch("CCE.securityhub.subprocess.run", collector):
        cli = app.test_cli_runner().invoke(args=["ops-snapshot"])
        assert cli.output.startswith("# CCE-OPS/1 ")
        csrf = login(client, "admin")
        assert client.post(
            "/dashboard/ops.prom?security_hub=1", data={"csrf_token": csrf}
        ).text.startswith("# CCE-OPS/1 ")
        app.config["ENV_PREFIX"] = "CCE_T_DEMO_OPS_"
        assert app.test_cli_runner().invoke(args=ARGS).exit_code == 1
        collector.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        OSError(ACCOUNT),
        subprocess.TimeoutExpired(ACCOUNT, 100),
        subprocess.CalledProcessError(2, ACCOUNT),
    ],
)
def test_no_leak_on_failure(app, collector, error):
    collector.side_effect = error
    with patch("CCE.securityhub.subprocess.run", collector):
        failure = app.test_cli_runner().invoke(args=ARGS)
    assert failure.exit_code == 1 and not failure.stdout
    assert ACCOUNT not in failure.stderr and "AWS 조회 실패" in failure.stderr


@pytest.mark.parametrize(
    "body",
    [
        {},
        [],
        result(high=False),
        result(high=-1),
        result(open=2**63),
        result(open=1, critical=2),
        {**result(), "unknown": 1},
    ],
)
def test_invalid_statistics_not_zero(body):
    with pytest.raises(click.ClickException):
        securityhub.summarize(body)


def test_scope_changes_with_aws_account_or_region(app):
    headers = set()
    for scope in (
        "123456789012:ap-northeast-2",
        "123456789012:us-east-1",
        "123456789013:us-east-1",
    ):
        with patch(
            "CCE.securityhub.collect",
            return_value=(scope, securityhub.summarize(result())),
        ):
            reply = app.test_cli_runner().invoke(args=ARGS)
        assert reply.exit_code == 0
        assert "cce_securityhub_open 0\n" in reply.output
        headers.add(reply.output.splitlines()[0].split()[-1])
    assert len(headers) == 3


@pytest.mark.skipif(
    os.getenv("TEST_CCE_OPS") != "1", reason="requires cargo build --release"
)
def test_rust_requires_aws(app, collector):
    with app.app_context():
        now = now_utc()
        db.session.add(CVESync(id="nvd", since=now, through=now, completed=now))
        db.session.commit()
    for severity, code in [(None, 2), ("Critical", 1), ("High", 0)]:
        if severity:
            collector.return_value.stdout = json.dumps(
                result(**{severity.lower(): 1, "open": 1})
            ).encode()
        with patch("CCE.securityhub.subprocess.run", collector):
            snapshot = app.test_cli_runner().invoke(args=ARGS if severity else ARGS[:1])
        assert snapshot.exit_code == 0
        answer = subprocess.run(
            [
                "target/release/cce-ops",
                "-",
                "--require-security-hub",
                "--check",
                "--format",
                "json",
            ],
            text=True,
            input=snapshot.output,
            capture_output=True,
            timeout=10,
            check=False,
        )
        assert answer.returncode == code
        if severity:
            parsed = json.loads(answer.stdout)
            assert parsed["security_hub"]
            assert parsed["block"] == (["cce_securityhub_critical"] if code else [])
            assert ACCOUNT not in answer.stdout
        else:
            assert not answer.stdout
