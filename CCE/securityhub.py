"""Optional, CLI-only Security Hub statistics. Never request finding details.

CLI에서 선택적으로 Security Hub 통계를 조회하며 개별 탐지 내역은 요청하지 않는다."""

import os
import re
from contextlib import closing

import click

SEVERITIES = {
    "fatal",
    "critical",
    "high",
    "medium",
    "low",
    "informational",
    "unknown",
    "other",
}


def request_rule(account, region):
    # Scope both the endpoint and findings, including in aggregation Regions.
    # 집계 리전에서도 엔드포인트와 탐지 범위를 모두 제한한다.
    return {
        "GroupByField": "severity",
        "Filters": {
            "CompositeOperator": "AND",
            "CompositeFilters": [
                {
                    "Operator": "AND",
                    "StringFilters": [
                        {
                            "FieldName": name,
                            "Filter": {"Value": value, "Comparison": "EQUALS"},
                        }
                        for name, value in (
                            ("cloud.account.uid", account),
                            ("cloud.region", region),
                        )
                    ],
                },
                {
                    "Operator": "OR",
                    "NumberFilters": [
                        {"FieldName": "status_id", "Filter": {"Eq": status}}
                        for status in (
                            1,
                            2,
                        )  # OCSF New, In Progress / OCSF 신규 및 처리 중 상태
                    ],
                },
            ],
        },
    }


def summarize(response):
    invalid = click.ClickException("Security Hub 심각도별 집계 형식을 확인하세요.")
    groups = response.get("GroupByResults")
    if not isinstance(groups, list) or len(groups) != 1 or "NextToken" in response:
        raise invalid
    group = groups[0]
    if not isinstance(group, dict) or group.get("GroupByField") != "severity":
        raise invalid
    rows = group.get("GroupByValues")
    if not isinstance(rows, list):
        raise invalid
    counts = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("FieldValue"), str):
            raise invalid
        key, count = row["FieldValue"].lower(), row.get("Count")
        if (
            key not in SEVERITIES
            or key in counts
            or type(count) is not int
            or count < 0
        ):
            raise invalid
        counts[key] = count
    total = sum(counts.values())
    if total >= 2**63:
        raise invalid
    return [
        ("securityhub_open", "Security Hub New or In Progress findings", total),
        (
            "securityhub_critical",
            "Open Critical or Fatal findings",
            counts.get("critical", 0) + counts.get("fatal", 0),
        ),
        ("securityhub_high", "Open High findings", counts.get("high", 0)),
        (
            "securityhub_unclassified",
            "Open Unknown or Other findings",
            counts.get("unknown", 0) + counts.get("other", 0),
        ),
    ]


def collect(prefix):
    account = os.getenv(prefix + "SECURITY_HUB_ACCOUNT_ID", "")
    region = os.getenv(prefix + "SECURITY_HUB_REGION", "")
    if not re.fullmatch(r"[0-9]{12}", account) or not re.fullmatch(
        r"[a-z]{2}(-[a-z0-9]+)+-[0-9]+", region
    ):
        raise click.ClickException(
            f"{prefix}SECURITY_HUB_ACCOUNT_ID와 {prefix}SECURITY_HUB_REGION을 확인하세요."
        )
    try:
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        raise click.ClickException("requirements-aws.txt를 설치하세요.") from None

    config = Config(
        connect_timeout=3,
        read_timeout=10,
        retries={"total_max_attempts": 2, "mode": "standard"},
        ignore_configured_endpoint_urls=True,
    )
    try:
        session = boto3.Session(region_name=region)
        with closing(session.client("sts", config=config)) as sts:
            if sts.get_caller_identity().get("Account") != account:
                raise click.ClickException("호출 계정과 설정한 AWS 계정이 다릅니다.")
        with closing(session.client("securityhub", config=config)) as hub:
            if not hasattr(hub, "get_finding_statistics_v2"):
                raise click.ClickException(
                    "Security Hub V2 통계 API를 지원하는 Boto3가 필요합니다."
                )
            result = hub.get_finding_statistics_v2(
                GroupByRules=[request_rule(account, region)], MaxStatisticResults=400
            )
    except (BotoCoreError, ClientError, OSError) as exc:
        raise click.ClickException(
            f"AWS 조회 실패({type(exc).__name__}). 인증, 리전, 권한과 연결을 확인하세요."
        ) from None
    return f"{account}:{region}", summarize(result)
