"""Verify provider scope, privacy and billing semantics without cloud access.

클라우드 연결 없이 공급자 범위, 개인정보 보호와 청구 기준을 검증한다."""

import json
import os
import subprocess
from datetime import UTC, date, datetime
from unittest.mock import Mock, patch

import botocore.session
import pytest
from botocore.validate import validate_parameters
from click.testing import CliRunner

from CCE import ecs_finops as aws
from CCE import gcp_finops as gcp
from CCE.finops import DAY, summarize

END = date(2026, 12, 20)
REGION = "ap-northeast-2"
ACCOUNT = "123456789012"
ARN = f"arn:aws:ecs:{REGION}:{ACCOUNT}"
SERVICE = {
    "serviceName": "sample-web",
    "clusterArn": ARN + ":cluster/test-cluster",
    "serviceArn": ARN + ":service/test-cluster/sample-web",
    "status": "ACTIVE",
    "taskDefinition": ARN + ":task-definition/sample:42",
    "desiredCount": 2,
    "runningCount": 2,
    "capacityProviderStrategy": [{"capacityProvider": "FARGATE_SPOT", "weight": 1}],
}
RUN = {
    "project_id": "sample-project",
    "location": "asia-northeast3",
    "service_name": "sample-web",
}
GKE = {
    "project_id": "sample-project",
    "location": "asia-northeast3",
    "cluster_name": "sample-cluster",
    "namespace_name": "sample-namespace",
}


def aws_clients():
    clients = {
        k: Mock() for k in ["sts", "ecs", "ce", "cloudwatch", "compute-optimizer"]
    }
    clients["sts"].get_caller_identity.return_value = {"Account": ACCOUNT}
    clients["ecs"].describe_services.return_value = {"services": [SERVICE]}
    clients["cloudwatch"].get_metric_statistics.return_value = {"Datapoints": []}
    return clients


def group(day, key, amount, unit="USD"):
    return {
        "TimePeriod": {"Start": str(day), "End": str(day + DAY)},
        "Estimated": True,
        "Groups": [
            {
                "Keys": [key],
                "Metrics": {"AmortizedCost": {"Unit": unit, "Amount": amount}},
            }
        ],
    }


def test_ecs_tag_pages_identity_and_sdk_contract():
    clients = aws_clients()
    ce = clients["ce"].get_cost_and_usage
    ce.side_effect = [
        {
            "ResultsByTime": [group(END - DAY, "cpu", "0.1234564")],
            "NextPageToken": "next",
        },
        {"ResultsByTime": [group(END - DAY, "memory", "0.0000002")]},
    ]
    clients["cloudwatch"].get_metric_statistics.return_value = {
        "Datapoints": [
            {
                "Timestamp": datetime(2026, 12, 19, tzinfo=UTC),
                "Unit": "Percent",
                "Average": 20,
                "Maximum": 73.3,
            }
        ]
    }
    clients["compute-optimizer"].get_ecs_service_recommendations.return_value = {
        "ecsServiceRecommendations": [
            {
                "serviceArn": SERVICE["serviceArn"],
                "accountId": ACCOUNT,
                "currentServiceConfiguration": {
                    "taskDefinitionArn": SERVICE["taskDefinition"],
                    "cpu": 1024,
                    "memory": 2048,
                },
                "lastRefreshTimestamp": datetime(2026, 12, 19, tzinfo=UTC),
                "finding": "Overprovisioned",
                "serviceRecommendationOptions": [
                    {
                        "cpu": 512,
                        "memory": 1024,
                        "savingsOpportunityAfterDiscounts": {
                            "estimatedMonthlySavings": {
                                "value": 1.125,
                                "currency": "USD",
                            }
                        },
                    }
                ],
            }
        ]
    }
    snap = aws.collect(
        clients.get,
        ACCOUNT,
        REGION,
        "test-cluster",
        "sample-web",
        "tag",
        ("CCEWorkload", "private-tag"),
        True,
        END,
    )
    assert snap["cpu"] == {"hours": 1, "peak_bp": 7330, "p95_bp": 2000}
    assert snap["cost"]["daily_micro"] == [None] * 13 + [123457]
    assert snap["optimizer"]["monthly_savings_cents"] == 113
    assert snap["ecs"]["spot_configured"]
    assert all(
        v not in json.dumps(snap)
        for v in [ACCOUNT, REGION, "test-cluster", "sample-web", "private-tag"]
    )
    query = ce.call_args_list[0].kwargs
    assert query["TimePeriod"] == {"Start": "2026-12-06", "End": "2026-12-20"}
    predicates = query["Filter"]["And"]
    assert [x["Dimensions"]["Values"][0] for x in predicates[:3]] == [
        ACCOUNT,
        REGION,
        "Amazon Elastic Container Service",
    ]
    assert predicates[-1]["Tags"]["Values"] == ["private-tag"]
    assert ce.call_args.kwargs["NextPageToken"] == "next"
    session = botocore.session.get_session()
    for service, client in clients.items():
        model = session.get_service_model(service)
        for method, _, kwargs in client.method_calls:
            operation = "".join(
                part.capitalize() for part in method.split("_")
            ).replace("Ecs", "ECS")
            validate_parameters(kwargs, model.operation_model(operation).input_shape)
    rust_check(snap)


def test_ecs_cli_no_billing_by_default(monkeypatch):
    for key, val in zip(
        ["ACCOUNT_ID", "REGION", "CLUSTER", "SERVICE"],
        [ACCOUNT, REGION, "test-cluster", "sample-web"],
        strict=True,
    ):
        monkeypatch.setenv("CCE_ECS_" + key, val)
    clients = aws_clients()
    with patch("boto3.Session") as factory:
        factory.return_value.client.side_effect = lambda name, **_: clients[name]
        result = CliRunner().invoke(aws.main, [])
        assert result.exit_code == 0, result.exception
        assert json.loads(result.output)["cost"] is None
        clients["ce"].get_cost_and_usage.assert_not_called()
        assert CliRunner().invoke(aws.main, ["--cost-scope", "tag"]).exit_code != 0
        clients["sts"].get_caller_identity.return_value = {"Account": "000000000000"}
        assert CliRunner().invoke(aws.main, ["--cost-scope", "regional"]).exit_code != 0
        clients["ecs"].describe_services.assert_called_once()


@pytest.mark.parametrize("invalid", ["unit", "duplicate", "date", "nan", "pagination"])
def test_ecs_reject_incomplete_or_invalid_cost(invalid):
    ce = Mock()
    row = group(
        END if invalid == "date" else END - DAY,
        "cpu",
        "NaN" if invalid == "nan" else "1",
        "EUR" if invalid == "unit" else "USD",
    )
    data = {"ResultsByTime": [row, row] if invalid == "duplicate" else [row]}
    if invalid == "pagination":
        data = {"ResultsByTime": [], "NextPageToken": "repeated"}
    ce.get_cost_and_usage.return_value = data
    with pytest.raises(ValueError):
        aws.costs(ce, ACCOUNT, REGION, END, None)


def test_optimizer_ignores_old_task_and_missing_statistics():
    opt = Mock()
    opt.get_ecs_service_recommendations.return_value = {
        "ecsServiceRecommendations": [
            {
                "accountId": ACCOUNT,
                "serviceArn": SERVICE["serviceArn"],
                "currentServiceConfiguration": {"taskDefinitionArn": "old"},
            }
        ]
    }
    assert aws.optimizer(opt, SERVICE, ACCOUNT) == {"finding": "Stale"}
    assert summarize({}) is None
    assert summarize({i: (i, 900) for i in range(1, 101)}) == {
        "p95_bp": 95,
        "peak_bp": 900,
        "hours": 100,
    }


def response(data):
    obj = Mock(status_code=200)
    obj.json.return_value = data
    return obj


@pytest.fixture()
def billing_env(monkeypatch):
    monkeypatch.setenv(
        "CCE_GCP_BILLING_TABLE",
        "billing-project.dataset.gcp_billing_export_resource_v1_ABC_DEF",
    )
    monkeypatch.setenv("CCE_GCP_BILLING_LOCATION", "US")


def daily(currency, day):
    return {"f": [{"v": str(day)}, {"v": currency}, {"v": "12000000"}]}


@pytest.mark.parametrize(
    ("platform", "labels", "align"),
    [("cloud-run", RUN, "ALIGN_PERCENTILE_95"), ("gke", GKE, "ALIGN_MEAN")],
)
def test_gcp_usage_and_billing(platform, labels, align, billing_env):
    session = Mock()
    point = {
        "interval": {"endTime": "2026-12-20T00:00:00Z"},
        "value": {"doubleValue": 1.2},
    }
    metrics = response({"timeSeries": [{"points": [point]}]})
    billing = response(
        {
            "jobComplete": True,
            "totalRows": "14",
            "rows": [daily("KRW", END - i * DAY) for i in range(1, 15)],
        }
    )
    session.request.side_effect = [metrics, metrics, billing]
    snap = gcp.collect(session, platform, labels, END, True)
    assert snap["cpu"]["p95_bp"] == 12000
    assert snap["cost"]["currency"] == "KRW"
    assert all(value not in json.dumps(snap) for value in labels.values())
    monitor = session.request.call_args_list[0].kwargs["params"]
    assert monitor["aggregation.perSeriesAligner"] == align
    assert monitor["aggregation.crossSeriesReducer"] == "REDUCE_MAX"
    assert all(v in monitor["filter"] for v in labels.values())
    params = session.request.call_args.kwargs["json"]
    assert params["maximumBytesBilled"] == str(1024**3)
    assert ("k8s-namespace" if platform == "gke" else "resource.global_name") in params[
        "query"
    ]
    assert all(v not in params["query"] for v in labels.values())
    assert {p["name"] for p in params["queryParameters"]} == set(labels) | {
        "start_date",
        "end_date",
    }
    rust_check(snap)


@pytest.mark.parametrize(
    "data",
    [
        {
            "jobComplete": True,
            "rows": [daily("USD", END - DAY), daily("KRW", END - 2 * DAY)],
            "totalRows": "2",
        },
        {"jobComplete": True, "rows": [], "totalRows": "0", "pageToken": "more"},
        {"errors": [{"message": "private"}]},
    ],
)
def test_gcp_reject_partial_or_mixed_currency(data, billing_env):
    session = Mock()
    session.request.return_value = response(data)
    with pytest.raises(ValueError):
        gcp.billing(session, GKE, END)


def test_gcp_no_billing_or_disclosure(monkeypatch):
    for key, value in zip(
        ["PROJECT", "LOCATION", "SERVICE"], RUN.values(), strict=True
    ):
        monkeypatch.setenv("CCE_GCP_" + key, value)
    with (
        patch("google.auth.default", return_value=(Mock(), None)),
        patch("google.auth.transport.requests.AuthorizedSession") as auth,
    ):
        session = auth.return_value.__enter__.return_value
        session.request.return_value = response({})
        out = CliRunner().invoke(gcp.main, ["cloud-run"])
        assert out.exit_code == 0, out.exception
        snap = json.loads(out.output)
        assert snap["scope"] == "usage-only" and snap["cpu"] is None
        assert session.request.call_count == 2
        monkeypatch.setenv("CCE_GCP_BILLING_TABLE", "invalid` private")
        out = CliRunner().invoke(gcp.main, ["cloud-run", "--billing"])
        assert out.exit_code != 0 and "private" not in out.output
        assert all(call.args[0] == "GET" for call in session.request.call_args_list)


def rust_check(snap):
    if not os.getenv("TEST_CCE_OPS"):
        return
    result = subprocess.run(
        ["target/release/cce-ops", "--finops", "--format", "json", "-"],
        text=True,
        input=json.dumps(snap),
        capture_output=True,
        check=True,
    )
    report = json.loads(result.stdout)
    assert report["snapshot"]["platform"] == snap["platform"]
    if snap["platform"] == "ecs":
        assert report["delta_micro"] is None
    else:
        assert report["current_micro"] == 84000000 and report["delta_micro"] == 0


def plan_clients():
    from CCE.savings_plans import RECOMMENDATION

    clients = aws_clients()
    ce = clients["ce"]
    ce.get_savings_plans_utilization.return_value = {
        "Total": {"Utilization": {"TotalCommitment": "200", "UsedCommitment": "190"}}
    }
    days = [
        {
            "TimePeriod": {
                "Start": str(END - i * DAY),
                "End": str(END - (i - 1) * DAY),
            },
            "Coverage": {
                "SpendCoveredBySavingsPlans": "10" if i == 1 else "0",
                "OnDemandCost": "5",
            },
        }
        for i in range(1, 8)
    ]
    ce.get_savings_plans_coverage.side_effect = [
        {"SavingsPlansCoverages": days[:3], "NextToken": "next"},
        {"SavingsPlansCoverages": days[3:]},
    ]
    ce.get_savings_plans_purchase_recommendation.return_value = {
        "Metadata": {"GenerationTimestamp": "2026-12-19T12:00:00Z"},
        "SavingsPlansPurchaseRecommendation": {
            **RECOMMENDATION,
            "SavingsPlansPurchaseRecommendationDetails": [
                {
                    "AccountId": ACCOUNT,
                    "CurrencyCode": "USD",
                    "HourlyCommitmentToPurchase": "0.123456",
                    "EstimatedOnDemandCostWithCurrentCommitment": "100",
                    "EstimatedOnDemandCost": "30",
                }
            ],
        },
    }
    return clients


def test_account_savings_plans_and_rust():
    clients = plan_clients()
    snap = aws.collect(
        clients.__getitem__,
        ACCOUNT,
        REGION,
        "test-cluster",
        "sample-web",
        "usage-only",
        None,
        False,
        END,
        plans=True,
        target=90,
    )
    data = snap["savings_plans"]
    assert data["coverage"] == {"covered_micro": 10000000, "on_demand_micro": 35000000}
    assert data["purchase"]["hourly_micro"] == 123456
    assert ACCOUNT not in json.dumps(snap)
    model = botocore.session.get_session().get_service_model("ce")
    for method, _, kwargs in clients["ce"].method_calls:
        operation = "".join(s.title() for s in method.split("_"))
        validate_parameters(kwargs, model.operation_model(operation).input_shape)
        assert kwargs["Filter"]["Dimensions"] == {
            "Key": "LINKED_ACCOUNT",
            "Values": [ACCOUNT],
        }
    assert (
        clients["ce"].get_savings_plans_coverage.call_args.kwargs["NextToken"] == "next"
    )
    rust_check(snap)


def test_savings_plans_missing_data_is_not_zero():
    ce = plan_clients()["ce"]
    ce.get_savings_plans_utilization.return_value = {}
    ce.get_savings_plans_coverage.side_effect = [{"SavingsPlansCoverages": []}]
    ce.get_savings_plans_purchase_recommendation.return_value = {
        "SavingsPlansPurchaseRecommendation": {}
    }
    result = aws.savings_plans.collect(ce, ACCOUNT, END, None)
    assert all(v is None for v in result.values())
    assert CliRunner().invoke(aws.main, ["--target-coverage", "90"]).exit_code == 2


@pytest.mark.parametrize(
    "key,value",
    [
        ("AccountId", "000000000000"),
        ("CurrencyCode", "EUR"),
        ("EstimatedOnDemandCost", "200"),
        ("HourlyCommitmentToPurchase", "-1"),
    ],
)
def test_savings_plans_invalid_recommendation(key, value):
    ce = plan_clients()["ce"]
    rec = ce.get_savings_plans_purchase_recommendation.return_value[
        "SavingsPlansPurchaseRecommendation"
    ]
    rec["SavingsPlansPurchaseRecommendationDetails"][0][key] = value
    with pytest.raises(ValueError):
        aws.savings_plans.collect(ce, ACCOUNT, END, 90)
