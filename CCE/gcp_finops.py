"""GCP FinOps Collector for Cloud Run services and GKE namespaces.

Cloud Run 서비스와 GKE 네임스페이스용 GCP FinOps Collector."""

import json
import os
import re
from datetime import UTC, datetime
from decimal import InvalidOperation

import click

from .finops import DAY, require, scaled, summarize


def setting(key, pattern):
    value = os.getenv("CCE_GCP_" + key, "")
    if not re.fullmatch(pattern, value):
        raise click.ClickException(f"CCE_GCP_{key} 설정을 확인하세요.")
    return value


def request(session, method, url, **options):
    response = session.request(
        method, url, timeout=35, allow_redirects=False, **options
    )
    response.raise_for_status()
    require(response.status_code == 200)
    data = response.json()
    require(
        not data.get("error")
        and not data.get("errors")
        and not data.get("unreachable")
        and not data.get("executionErrors")
    )
    return data


def usage(session, labels, platform, end, kind):
    run = platform == "cloud-run"
    resource = "cloud_run_revision" if run else "k8s_container"
    metric = (
        f"run.googleapis.com/container/{kind}/utilizations"
        if run
        else f"kubernetes.io/container/{kind}/request_utilization"
    )
    filters = [f'metric.type = "{metric}"', f'resource.type = "{resource}"']
    filters.extend(f'resource.labels.{k} = "{v}"' for k, v in labels.items())
    project = labels["project_id"]
    url = f"https://monitoring.googleapis.com/v3/projects/{project}/timeSeries"
    params = {
        "filter": " AND ".join(filters),
        "interval.startTime": f"{end - 7 * DAY}T00:00:00Z",
        "interval.endTime": f"{end}T00:00:00Z",
        "aggregation.alignmentPeriod": "3600s",
        "aggregation.perSeriesAligner": "ALIGN_PERCENTILE_95" if run else "ALIGN_MEAN",
        "aggregation.crossSeriesReducer": "REDUCE_MAX",
        "view": "FULL",
    }
    hours = {}
    stop = datetime.combine(end, datetime.min.time(), tzinfo=UTC)
    for _ in range(10):
        data = request(session, "GET", url, params=params)
        for series in data.get("timeSeries", []):
            for point in series["points"]:
                stamp = datetime.fromisoformat(point["interval"]["endTime"])
                require(
                    stop - 7 * DAY < stamp <= stop
                    and stamp not in hours
                    and stamp.minute == stamp.second == stamp.microsecond == 0
                )
                bp = scaled(point["value"]["doubleValue"], 10000)
                hours[stamp] = (bp, bp)
        if not data.get("nextPageToken"):
            return summarize(hours)
        params["pageToken"] = data["nextPageToken"]
    raise ValueError("pagination limit")


def billing(session, labels, end):
    table = setting(
        "BILLING_TABLE",
        r"[a-z][a-z0-9-]{4,28}[a-z0-9]\.[A-Za-z0-9_]+\.gcp_billing_export_resource_v1_[A-Za-z0-9_]+",
    )
    dataset_location = setting("BILLING_LOCATION", r"[A-Za-z0-9-]{2,40}")
    project = labels["project_id"]
    if "service_name" in labels:
        conditions = """service.description = 'Cloud Run' AND location.region = @location
        AND (resource.name = @service_name OR ENDS_WITH(resource.global_name, CONCAT('/services/', @service_name)))"""
    else:
        conditions = " AND ".join(
            f"EXISTS (SELECT 1 FROM UNNEST(labels) AS l WHERE l.key = '{key}' AND l.value = @{param})"
            for key, param in (
                ("goog-k8s-cluster-name", "cluster_name"),
                ("goog-k8s-cluster-location", "location"),
                ("k8s-namespace", "namespace_name"),
            )
        )
    # Correlated credit sum avoids multiplying the base cost for multi-credit rows.
    # 크레딧이 여러 개인 행에서 원가가 중복되지 않도록 상관 서브쿼리로 크레딧을 합산한다.
    query = f"""SELECT DATE(usage_start_time) AS usage_day, currency,
      CAST(ROUND(SUM(CAST(cost AS NUMERIC) + IFNULL(
        (SELECT SUM(CAST(c.amount AS NUMERIC)) FROM UNNEST(credits) AS c), 0)) * 1000000) AS INT64) AS micros
      FROM `{table}`
      WHERE project.id = @project_id
        AND usage_start_time >= TIMESTAMP(@start_date) AND usage_start_time < TIMESTAMP(@end_date)
        AND ({conditions})
      GROUP BY usage_day, currency ORDER BY usage_day"""
    start = end - 14 * DAY
    values = {**labels, "start_date": str(start), "end_date": str(end)}
    body = {
        "query": query,
        "useLegacySql": False,
        "parameterMode": "NAMED",
        "queryParameters": [
            {
                "name": k,
                "parameterType": {"type": "STRING"},
                "parameterValue": {"value": v},
            }
            for k, v in values.items()
        ],
        "location": dataset_location,
        "timeoutMs": 25000,
        "maximumBytesBilled": str(1024**3),
    }
    data = request(
        session,
        "POST",
        f"https://bigquery.googleapis.com/bigquery/v2/projects/{project}/queries",
        json=body,
    )
    if not data.get("jobComplete"):
        raise click.ClickException(
            "BigQuery 실행 시간 초과. 작업 이력과 처리량을 확인한 후 재시도하세요."
        )
    rows = data.get("rows", [])
    require(not data.get("pageToken") and len(rows) == int(data["totalRows"]))
    days = {str(start + i * DAY): None for i in range(14)}
    currency = None
    for row in rows:
        day, unit, amount = (cell["v"] for cell in row["f"])
        require(
            day in days
            and days[day] is None
            and re.fullmatch("[A-Z]{3}", unit)
            and currency in (None, unit)
        )
        currency = unit
        days[day] = int(amount)
    return {
        "daily_micro": list(days.values()),
        "currency": currency or "XXX",
        "estimated": True,
    }


def collect(session, platform, labels, end, include_cost):
    scope = "service" if platform == "cloud-run" else "namespace"
    return {
        "schema": "cce-finops/1",
        "platform": platform,
        "end_exclusive": end.isoformat(),
        "scope": scope if include_cost else "usage-only",
        "cpu": usage(session, labels, platform, end, "cpu"),
        "memory": usage(session, labels, platform, end, "memory"),
        "cost": billing(session, labels, end) if include_cost else None,
    }


@click.command()
@click.argument("platform", type=click.Choice(["cloud-run", "gke"]))
@click.option(
    "--billing",
    "include_cost",
    is_flag=True,
    help="BigQuery 상세 결제 내보내기를 조회합니다. 쿼리별 처리 한도 1 GiB.",
)
def main(platform, include_cost):
    """Analyze a Cloud Run service or a GKE namespace.

    GCP FinOps Collector · Cloud Run 서비스 또는 GKE 네임스페이스를 분석합니다."""
    name = r"[a-z0-9][a-z0-9-]{0,62}"
    labels = {
        "project_id": setting("PROJECT", r"[a-z][a-z0-9-]{4,28}[a-z0-9]"),
        "location": setting("LOCATION", name),
    }
    if platform == "cloud-run":
        labels["service_name"] = setting("SERVICE", name)
    else:
        labels.update(
            cluster_name=setting("CLUSTER", name),
            namespace_name=setting("NAMESPACE", name),
        )
    try:
        import google.auth
        from google.auth.exceptions import GoogleAuthError
        from google.auth.transport.requests import AuthorizedSession
        from requests.exceptions import RequestException
    except ImportError:
        raise click.ClickException("requirements-gcp.txt를 설치하세요.") from None
    scopes = ["https://www.googleapis.com/auth/monitoring.read"]
    if include_cost:
        scopes.append("https://www.googleapis.com/auth/bigquery")
    end = datetime.now(UTC).date() - DAY
    try:
        credentials, _ = google.auth.default(scopes=scopes)
        with AuthorizedSession(credentials) as session:
            data = collect(session, platform, labels, end, include_cost)
    except (
        GoogleAuthError,
        RequestException,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        InvalidOperation,
        OSError,
    ) as exc:
        raise click.ClickException(
            f"GCP 조회 실패({type(exc).__name__}). ADC, 리소스 범위, 권한과 BigQuery 한도를 확인하세요."
        ) from None
    click.echo(json.dumps(data, allow_nan=False))


if __name__ == "__main__":
    main()
