"""Exercise the SDK model without network, local AWS profiles or credentials.

네트워크, 로컬 AWS 프로필과 자격증명 없이 SDK 모델을 검증한다."""

import json
import os
import subprocess
from unittest.mock import patch

import boto3
import click
import pytest
from botocore import UNSIGNED
from botocore.config import Config
from botocore.stub import Stubber
from botocore.validate import validate_parameters

from CCE import securityhub
from CCE.models import CVESync, db
from CCE.remediation import now_utc

from .support import login

ACCOUNT = "123456789012"
REGION = "ap-northeast-2"
ARGS = ["ops-snapshot", "--security-hub"]


def result(*rows):
    return {
        "GroupByResults": [
            {
                "GroupByField": "severity",
                "GroupByValues": [
                    {"FieldValue": level, "Count": n} for level, n in rows
                ],
            }
        ]
    }


@pytest.fixture()
def clients(monkeypatch):
    for name in tuple(os.environ):
        if name.startswith("AWS_"):
            monkeypatch.delenv(name)
    for name in ("AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE"):
        monkeypatch.setenv(name, os.devnull)
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("CCE_SECURITY_HUB_ACCOUNT_ID", ACCOUNT)
    monkeypatch.setenv("CCE_SECURITY_HUB_REGION", REGION)
    session = boto3.Session(region_name=REGION)
    cfg = Config(signature_version=UNSIGNED)
    sts = session.client("sts", config=cfg)
    hub = session.client("securityhub", config=cfg)
    with (
        Stubber(sts) as identity,
        Stubber(hub) as stats,
        patch("boto3.Session") as factory,
    ):
        factory.return_value.client.side_effect = lambda service, config: {
            "sts": sts,
            "securityhub": hub,
        }[service]
        yield identity, stats, factory, hub
        identity.assert_no_pending_responses()
        stats.assert_no_pending_responses()
    sts.close()
    hub.close()


def test_securityhub_aggregate(app, clients):
    identity, stats, factory, hub = clients
    rule = securityhub.request_rule(ACCOUNT, REGION)
    expected = {"GroupByRules": [rule], "MaxStatisticResults": 400}
    validate_parameters(
        expected,
        hub.meta.service_model.operation_model("GetFindingStatisticsV2").input_shape,
    )
    assert rule["GroupByField"] == "severity"
    assert rule["Filters"]["CompositeOperator"] == "AND"
    scope, status = rule["Filters"]["CompositeFilters"]
    assert scope["Operator"] == "AND" and status["Operator"] == "OR"
    assert [
        (f["FieldName"], f["Filter"]["Comparison"], f["Filter"]["Value"])
        for f in scope["StringFilters"]
    ] == [("cloud.account.uid", "EQUALS", ACCOUNT), ("cloud.region", "EQUALS", REGION)]
    assert status["NumberFilters"] == [
        {"FieldName": "status_id", "Filter": {"Eq": n}} for n in (1, 2)
    ]
    identity.add_response("get_caller_identity", {"Account": ACCOUNT}, {})
    stats.add_response(
        "get_finding_statistics_v2",
        result(
            ("Fatal", 1),
            ("Critical", 2),
            ("High", 4),
            ("Low", 8),
            ("Unknown", 1),
            ("Other", 2),
        ),
        expected,
    )
    response = app.test_cli_runner().invoke(args=ARGS)
    assert response.exit_code == 0, response.exception
    factory.assert_called_once_with(region_name=REGION)
    assert response.output.startswith("# CCE-OPS/2 ")
    assert ACCOUNT not in response.output and REGION not in response.output
    assert "cce_securityhub_critical 3\n" in response.output
    assert "cce_securityhub_high 4\n" in response.output
    assert "cce_securityhub_open 18\n" in response.output
    assert "cce_securityhub_unclassified 3\n" in response.output


def test_no_implicit_aws(app, client, clients):
    _, _, factory, _ = clients
    cli = app.test_cli_runner().invoke(args=["ops-snapshot"])
    assert cli.output.startswith("# CCE-OPS/1 ")
    csrf = login(client, "admin")
    assert client.post(
        "/dashboard/ops.prom?security_hub=1", data={"csrf_token": csrf}
    ).text.startswith("# CCE-OPS/1 ")
    app.config["ENV_PREFIX"] = "CCE_T_DEMO_OPS_"
    assert app.test_cli_runner().invoke(args=ARGS).exit_code == 1
    factory.assert_not_called()


def test_aws_mismatch_and_denial(app, clients):
    identity, stats, factory, _ = clients
    identity.add_response("get_caller_identity", {"Account": "000000000000"})
    mismatch = app.test_cli_runner().invoke(args=ARGS)
    assert mismatch.exit_code == 1 and not mismatch.stdout
    assert "계정" in mismatch.stderr
    assert factory.return_value.client.call_count == 1
    identity.add_response("get_caller_identity", {"Account": ACCOUNT})
    stats.add_client_error(
        "get_finding_statistics_v2", "AccessDeniedException", service_message=ACCOUNT
    )
    failure = app.test_cli_runner().invoke(args=ARGS)
    assert failure.exit_code == 1 and not failure.stdout
    assert ACCOUNT not in failure.stderr and "AWS 조회 실패" in failure.stderr


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"GroupByResults": []},
        {"GroupByResults": [{"GroupByField": "severity"}]},
        {"GroupByResults": [{"GroupByField": "title", "GroupByValues": []}]},
        result(("High", False)),
        result(("High", -1)),
        result(("High", 2**63)),
        result(("High", 1), ("HIGH", 1)),
        result(("unexpected", 1)),
        {**result(), "NextToken": "partial"},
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
def test_rust_requires_aws(app, clients):
    identity, stats, _, _ = clients
    with app.app_context():
        now = now_utc()
        db.session.add(CVESync(id="nvd", since=now, through=now, completed=now))
        db.session.commit()
    for severity, code in [(None, 2), ("Critical", 1), ("High", 0)]:
        if severity:
            identity.add_response("get_caller_identity", {"Account": ACCOUNT})
            stats.add_response("get_finding_statistics_v2", result((severity, 1)))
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
