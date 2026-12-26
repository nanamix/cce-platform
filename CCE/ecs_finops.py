"""ECS FinOps Collector. Read-only AWS access. No Flask app, database or report keys needed.

ECS FinOps Collector는 AWS를 읽기 전용으로 조회하며 Flask 앱, DB, 보고서 키가 필요 없다."""

import json
import os
import re
from contextlib import ExitStack, closing
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import click

from . import savings_plans
from .finops import DAY, require, scaled, summarize

METRIC = "AmortizedCost"


def costs(ce, account, region, end, tag):
    """Return 14 daily amounts. Empty groups are unknown, never implicit zero.

    14일간의 일별 금액을 반환하며 빈 그룹은 미확인으로 처리한다."""
    start = end - 14 * DAY
    filters = [
        {"Dimensions": {"Key": key, "Values": [value]}}
        for key, value in (
            ("LINKED_ACCOUNT", account),
            ("REGION", region),
            ("SERVICE", "Amazon Elastic Container Service"),
        )
    ]
    if tag:
        filters.append(
            {"Tags": {"Key": tag[0], "Values": [tag[1]], "MatchOptions": ["EQUALS"]}}
        )
    request = {
        "TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()},
        "Granularity": "DAILY",
        "Metrics": [METRIC],
        "Filter": {"And": filters},
        "GroupBy": [{"Type": "DIMENSION", "Key": "USAGE_TYPE"}],
    }
    days = {(start + i * DAY).isoformat(): {} for i in range(14)}
    estimated = False
    seen = set()
    for _ in range(10):
        response = ce.get_cost_and_usage(**request)
        rows = response["ResultsByTime"]
        require(isinstance(rows, list))
        for row in rows:
            period = row["TimePeriod"]
            day = period["Start"]
            require(
                day in days
                and period["End"]
                == (datetime.fromisoformat(day).date() + DAY).isoformat()
            )
            require(type(row["Estimated"]) is bool and isinstance(row["Groups"], list))
            estimated |= row["Estimated"]
            for group in row["Groups"]:
                (key,) = group["Keys"]
                metric = group["Metrics"][METRIC]
                require(key and key not in days[day] and metric["Unit"] == "USD")
                amount = Decimal(metric["Amount"])
                require(amount.is_finite() and abs(amount) <= 10**9)
                days[day][key] = amount
        token = response.get("NextPageToken")
        if not token:
            break
        require(token not in seen)
        seen.add(token)
        request["NextPageToken"] = token
    else:
        raise ValueError("page limit")
    # Round once per day, preserving credits and very small charges.
    # 크레딧과 소액 요금을 보존하기 위해 일별 합산 후 한 번만 반올림한다.
    amounts = [
        int(
            (sum(groups.values()) * 1_000_000).to_integral_value(rounding=ROUND_HALF_UP)
        )
        if groups
        else None
        for groups in days.values()
    ]
    return {"currency": "USD", "daily_micro": amounts, "estimated": estimated}


def utilization(cw, cluster, service, end, metric):
    stop = datetime.combine(end, datetime.min.time(), tzinfo=UTC)
    start = stop - 7 * DAY
    points = cw.get_metric_statistics(
        Namespace="AWS/ECS",
        MetricName=metric,
        Dimensions=[
            {"Name": "ClusterName", "Value": cluster},
            {"Name": "ServiceName", "Value": service},
        ],
        StartTime=start,
        EndTime=stop,
        Period=3600,
        Statistics=["Average", "Maximum"],
    )["Datapoints"]
    require(isinstance(points, list))
    hours = {}
    for point in points:
        stamp = point["Timestamp"]
        require(
            start <= stamp < stop and stamp not in hours and point["Unit"] == "Percent"
        )
        require(stamp.minute == stamp.second == stamp.microsecond == 0)
        avg = scaled(point["Average"], 100)
        peak = scaled(point["Maximum"], 100)
        require(avg <= peak)
        hours[stamp] = (avg, peak)
    return summarize(hours)


def optimizer(client, service, account):
    response = client.get_ecs_service_recommendations(
        serviceArns=[service["serviceArn"]]
    )
    require(not response.get("errors") and not response.get("nextToken"))
    rows = response["ecsServiceRecommendations"]
    require(isinstance(rows, list))
    if not rows:
        return {"finding": "Unavailable"}
    (row,) = rows
    require(row["accountId"] == account and row["serviceArn"] == service["serviceArn"])
    current = row["currentServiceConfiguration"]
    if current.get("taskDefinitionArn") != service["taskDefinition"]:
        return {"finding": "Stale"}
    result = {
        "finding": row["finding"],
        "refreshed": row["lastRefreshTimestamp"].astimezone(UTC).date().isoformat(),
    }
    options = row.get("serviceRecommendationOptions", [])
    if options:
        option = options[0]
        result.update(
            cpu_units=option["cpu"],
            memory_mib=option["memory"],
            current_cpu_units=current["cpu"],
            current_memory_mib=current["memory"],
        )
        savings = option.get("savingsOpportunityAfterDiscounts", {}).get(
            "estimatedMonthlySavings"
        )
        if savings:
            require(savings["currency"] == "USD")
            result["monthly_savings_cents"] = scaled(savings["value"], 100)
    return result


def collect(
    client,
    account,
    region,
    cluster,
    service,
    scope,
    tag,
    recommend,
    end,
    *,
    plans=False,
    target=None,
):
    if client("sts").get_caller_identity()["Account"] != account:
        raise click.ClickException("호출 계정과 지정 계정이 다릅니다.")
    result = client("ecs").describe_services(cluster=cluster, services=[service])
    require(not result.get("failures"))
    (row,) = result["services"]
    require(row["serviceName"] == service and row["status"] == "ACTIVE")
    require(row["clusterArn"] == f"arn:aws:ecs:{region}:{account}:cluster/{cluster}")
    providers = {
        item["capacityProvider"]
        for item in row.get("capacityProviderStrategy", [])
        if item.get("weight", 0) or item.get("base", 0)
    }
    launch = row.get("launchType")
    if providers:
        launch = "FARGATE" if providers <= {"FARGATE", "FARGATE_SPOT"} else "OTHER"
    if launch not in ("FARGATE", "EC2"):
        launch = "OTHER"
    snapshot = {
        "schema": "cce-finops/1",
        "platform": "ecs",
        "end_exclusive": end.isoformat(),
        "ecs": {
            "launch": launch,
            "spot_configured": "FARGATE_SPOT" in providers,
            "desired": row["desiredCount"],
            "running": row["runningCount"],
        },
        "scope": scope,
        "cost": None,
        "optimizer": None,
    }
    if recommend:
        if launch != "FARGATE":
            raise click.ClickException(
                "Compute Optimizer는 Fargate 서비스만 지정하세요."
            )
        snapshot["optimizer"] = optimizer(client("compute-optimizer"), row, account)
    cw = client("cloudwatch")
    for name in ("CPU", "Memory"):
        snapshot[name.lower()] = utilization(
            cw, cluster, service, end, name + "Utilization"
        )
    if scope != "usage-only":
        snapshot["cost"] = costs(client("ce"), account, region, end, tag)
    if plans:
        snapshot["savings_plans"] = savings_plans.collect(
            client("ce"), account, end, target
        )
    return snapshot


@click.command()
@click.option(
    "--cost-scope",
    type=click.Choice(["usage-only", "tag", "regional"]),
    default="usage-only",
    show_default=True,
    help="tag와 regional은 유료 Cost Explorer API를 호출합니다.",
)
@click.option(
    "--optimizer",
    "recommend",
    is_flag=True,
    help="Fargate용 Compute Optimizer 권고를 조회합니다.",
)
@click.option(
    "--savings-plans",
    "plans",
    is_flag=True,
    help="계정의 Savings Plans 이용률·충당률과 Compute 구매 권고를 조회합니다. 유료 API를 사용합니다.",
)
@click.option(
    "--target-coverage",
    "target",
    type=click.IntRange(1, 100),
    help="추가 충당 시나리오의 목표 비율(%)입니다. --savings-plans가 필요합니다.",
)
def main(cost_scope, recommend, plans, target):
    """Export utilization and cost aggregates for the selected ECS service as JSON.

    ECS FinOps Collector · 선택한 서비스의 사용률과 비용 집계를 JSON으로 출력합니다."""
    if target is not None and not plans:
        raise click.UsageError("--target-coverage는 --savings-plans와 함께 사용하세요.")
    account, region, cluster, service = (
        os.getenv("CCE_ECS_" + key, "")
        for key in ("ACCOUNT_ID", "REGION", "CLUSTER", "SERVICE")
    )
    if not (
        re.fullmatch(r"[0-9]{12}", account)
        and re.fullmatch(r"[a-z]{2}(-[a-z0-9]+)+-[0-9]+", region)
        and all(re.fullmatch(r"[A-Za-z0-9_-]{1,255}", x) for x in (cluster, service))
    ):
        raise click.ClickException(
            "CCE_ECS_ACCOUNT_ID, REGION, CLUSTER, SERVICE 설정을 확인하세요."
        )
    tag = None
    if cost_scope == "tag":
        tag = (os.getenv("CCE_ECS_TAG_KEY"), os.getenv("CCE_ECS_TAG_VALUE"))
        if not all(tag):
            raise click.ClickException(
                "CCE_ECS_TAG_KEY와 CCE_ECS_TAG_VALUE가 필요합니다."
            )
    try:
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        raise click.ClickException("requirements-aws.txt를 설치하세요.") from None
    end = datetime.now(UTC).date() - DAY
    config = Config(
        connect_timeout=3,
        read_timeout=15,
        retries={"total_max_attempts": 2},
        ignore_configured_endpoint_urls=True,
    )
    try:
        session = boto3.Session(region_name=region)
        with ExitStack() as stack:

            def client(name):
                endpoint = "us-east-1" if name == "ce" else region
                return stack.enter_context(
                    closing(session.client(name, region_name=endpoint, config=config))
                )

            data = collect(
                client,
                account,
                region,
                cluster,
                service,
                cost_scope,
                tag,
                recommend,
                end,
                plans=plans,
                target=target,
            )
    except (
        BotoCoreError,
        ClientError,
        KeyError,
        TypeError,
        AttributeError,
        ValueError,
        InvalidOperation,
        OSError,
    ) as exc:
        raise click.ClickException(
            f"ECS 집계 실패({type(exc).__name__}). 권한과 조회 범위, 응답 형식을 확인하세요."
        ) from None
    click.echo(json.dumps(data, allow_nan=False))


if __name__ == "__main__":
    main()
