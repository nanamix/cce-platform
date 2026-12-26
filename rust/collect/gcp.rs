//! Aggregate Cloud Run or GKE usage and opt-in billing using ADC.
//! ADC로 Cloud Run 또는 GKE 사용률을 집계하고 선택 시 비용도 조회한다.

use super::{setting, summarize};
use chrono::{DateTime, Days, NaiveDate};
use google_cloud_auth::credentials::{Builder, CacheableResource, Credentials};
use reqwest::{Client, RequestBuilder, StatusCode, Url};
use rust_decimal::{Decimal, RoundingStrategy};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{collections::BTreeMap, time::Duration};

type Result<T> = std::result::Result<T, &'static str>;
type Labels = BTreeMap<&'static str, String>;

const AUTH: &str = "GCP 애플리케이션 기본 사용자 인증 정보(ADC)를 확인하세요.";
const REQUEST: &str = "GCP 조회에 실패했습니다. 네트워크, IAM 권한과 API 설정을 확인하세요.";
const INVALID: &str = "GCP 응답의 필드, 조회 기간 또는 집계 범위를 확인하세요.";
const NAME: &str = "[a-z0-9][a-z0-9-]{0,62}";
const PROJECT: &str = "[a-z][a-z0-9-]{4,28}[a-z0-9]";
const TABLE: &str =
    r"[a-z][a-z0-9-]{4,28}[a-z0-9]\.[A-Za-z0-9_]+\.gcp_billing_export_resource_v1_[A-Za-z0-9_]+";

async fn request(req: RequestBuilder, credentials: &Credentials) -> Result<Value> {
    let CacheableResource::New { data: headers, .. } = credentials
        .headers(http::Extensions::new())
        .await
        .map_err(|_| AUTH)?
    else {
        return Err(AUTH);
    };
    let mut response = req.headers(headers).send().await.map_err(|_| REQUEST)?;
    if response.status() != StatusCode::OK {
        return Err(REQUEST);
    }
    // Bound each decoded page and never expose raw provider errors.
    // 페이지별 응답 크기를 제한하고 공급자의 오류 원문은 노출하지 않는다.
    let mut bytes = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(|_| REQUEST)? {
        if bytes.len() + chunk.len() > 4 * 1024 * 1024 {
            return Err(INVALID);
        }
        bytes.extend_from_slice(&chunk);
    }
    let value: Value = serde_json::from_slice(&bytes).map_err(|_| INVALID)?;
    check_response(&value)?;
    Ok(value)
}

fn check_response(value: &Value) -> Result<()> {
    if !value.is_object()
        || value.get("error").is_some()
        || ["errors", "unreachable", "executionErrors"]
            .iter()
            .any(|k| {
                value
                    .get(k)
                    .is_some_and(|v| !v.as_array().is_some_and(Vec::is_empty))
            })
    {
        return Err(INVALID);
    }
    Ok(())
}

fn monitoring_url(labels: &Labels, end: NaiveDate, kind: &str) -> Result<Url> {
    let run = labels.contains_key("service_name");
    let (resource, metric, align) = if run {
        (
            "cloud_run_revision",
            format!("run.googleapis.com/container/{kind}/utilizations"),
            "ALIGN_PERCENTILE_95",
        )
    } else {
        (
            "k8s_container",
            format!("kubernetes.io/container/{kind}/request_utilization"),
            "ALIGN_MEAN",
        )
    };
    let mut filter = format!(r#"metric.type = "{metric}" AND resource.type = "{resource}""#);
    for (key, value) in labels {
        filter.push_str(&format!(r#" AND resource.labels.{key} = "{value}""#));
    }
    let start = end.checked_sub_days(Days::new(7)).ok_or(INVALID)?;
    let mut url = Url::parse(&format!(
        "https://monitoring.googleapis.com/v3/projects/{}/timeSeries",
        labels["project_id"]
    ))
    .map_err(|_| INVALID)?;
    url.query_pairs_mut()
        .append_pair("filter", &filter)
        .append_pair("interval.startTime", &format!("{start}T00:00:00Z"))
        .append_pair("interval.endTime", &format!("{end}T00:00:00Z"))
        .append_pair("aggregation.alignmentPeriod", "3600s")
        .append_pair("aggregation.perSeriesAligner", align)
        .append_pair("aggregation.crossSeriesReducer", "REDUCE_MAX")
        .append_pair("view", "FULL");
    Ok(url)
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Page {
    #[serde(default)]
    time_series: Vec<Series>,
    #[serde(default)]
    next_page_token: String,
}

#[derive(Deserialize)]
struct Series {
    points: Vec<Value>,
}

fn append_page(data: Value, stop: i64, hours: &mut BTreeMap<i64, (u64, u64)>) -> Result<String> {
    let page: Page = serde_json::from_value(data).map_err(|_| INVALID)?;
    for point in page
        .time_series
        .into_iter()
        .flat_map(|series| series.points)
    {
        let raw = point["interval"]["endTime"].as_str().ok_or(INVALID)?;
        let time = DateTime::parse_from_rfc3339(raw).map_err(|_| INVALID)?;
        let stamp = time.timestamp();
        // Monitoring buckets end in (start, stop], including midnight UTC.
        // Monitoring 집계는 UTC 자정을 포함한 (시작, 종료] 구간을 사용한다.
        if stamp <= stop - 7 * 86400
            || stamp > stop
            || stamp % 3600 != 0
            || time.timestamp_subsec_nanos() != 0
        {
            return Err(INVALID);
        }
        let value = point["value"]["doubleValue"].as_number().ok_or(INVALID)?;
        let ratio = value.to_string().parse::<Decimal>().map_err(|_| INVALID)?;
        if ratio < Decimal::ZERO {
            return Err(INVALID);
        }
        let scaled = ratio
            .checked_mul(Decimal::from(10_000))
            .ok_or(INVALID)?
            .round_dp_with_strategy(0, RoundingStrategy::MidpointAwayFromZero);
        let bp = u64::from(u32::try_from(scaled).map_err(|_| INVALID)?);
        if hours.insert(stamp, (bp, bp)).is_some() {
            return Err(INVALID);
        }
    }
    Ok(page.next_page_token)
}

async fn usage(
    client: &Client,
    labels: &Labels,
    end: NaiveDate,
    kind: &str,
    fetch: &impl AsyncFn(RequestBuilder) -> Result<Value>,
) -> Result<Value> {
    let base = monitoring_url(labels, end, kind)?;
    let stop = end
        .and_hms_opt(0, 0, 0)
        .ok_or(INVALID)?
        .and_utc()
        .timestamp();
    let mut hours = BTreeMap::new();
    let mut url = base.clone();
    for _ in 0..10 {
        let token = append_page(fetch(client.get(url)).await?, stop, &mut hours)?;
        if token.is_empty() {
            return Ok(summarize(hours.into_values().collect()));
        }
        url = base.clone();
        url.query_pairs_mut().append_pair("pageToken", &token);
    }
    Err("Cloud Monitoring 페이지 한도를 초과했습니다.")
}

fn billing_query(labels: &Labels, end: NaiveDate, table: &str, location: &str) -> Result<Value> {
    let conditions = if labels.contains_key("service_name") {
        "service.description = 'Cloud Run' AND location.region = @location
         AND (resource.name = @service_name OR ENDS_WITH(resource.global_name, CONCAT('/services/', @service_name)))".to_owned()
    } else {
        [
            ("goog-k8s-cluster-name", "cluster_name"),
            ("goog-k8s-cluster-location", "location"),
            ("k8s-namespace", "namespace_name"),
        ].map(|(key, param)| format!("EXISTS (SELECT 1 FROM UNNEST(labels) AS l WHERE l.key = '{key}' AND l.value = @{param})")).join(" AND ")
    };
    // Aggregate credits per row before summing to avoid multiplying base costs.
    // 크레딧이 여러 개인 행도 원가를 한 번만 더하도록 행별로 크레딧을 먼저 합산한다.
    let sql = format!("SELECT DATE(usage_start_time) AS usage_day, currency,
        CAST(ROUND(SUM(CAST(cost AS NUMERIC) + IFNULL(
            (SELECT SUM(CAST(c.amount AS NUMERIC)) FROM UNNEST(credits) AS c), 0)) * 1000000) AS INT64) AS micros
        FROM `{table}`
        WHERE project.id = @project_id
          AND usage_start_time >= TIMESTAMP(@start_date) AND usage_start_time < TIMESTAMP(@end_date)
          AND ({conditions})
        GROUP BY usage_day, currency ORDER BY usage_day");
    let mut params = labels.clone();
    params.insert(
        "start_date",
        end.checked_sub_days(Days::new(14))
            .ok_or(INVALID)?
            .to_string(),
    );
    params.insert("end_date", end.to_string());
    let params: Vec<_> = params
        .iter()
        .map(|(k, v)| {
            json!({
                "name": k, "parameterType": {"type": "STRING"}, "parameterValue": {"value": v}
            })
        })
        .collect();
    Ok(json!({
        "query":sql,"useLegacySql":false,"parameterMode":"NAMED","queryParameters":params,
        "location":location,"timeoutMs":25000,"maximumBytesBilled":"1073741824"
    }))
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct QueryResult {
    total_rows: String,
    #[serde(default)]
    page_token: String,
    #[serde(default)]
    rows: Vec<QueryRow>,
}

#[derive(Deserialize)]
struct QueryRow {
    f: [Cell; 3],
}

#[derive(Deserialize)]
struct Cell {
    v: String,
}

fn billing_result(data: Value, end: NaiveDate) -> Result<Value> {
    if data["jobComplete"] != true {
        return Err("BigQuery 실행 미완료. 작업 이력과 처리량을 확인한 후 재시도하세요.");
    }
    let data: QueryResult = serde_json::from_value(data).map_err(|_| INVALID)?;
    if !data.page_token.is_empty() || data.total_rows != data.rows.len().to_string() {
        return Err(INVALID);
    }
    let mut days = [None; 14];
    let mut currency = None;
    for row in data.rows {
        let [day, unit, amount] = row.f.map(|c| c.v);
        let date = day.parse::<NaiveDate>().map_err(|_| INVALID)?;
        let offset = (end - date).num_days();
        if !(1..=14).contains(&offset)
            || date.to_string() != day
            || unit.len() != 3
            || !unit.bytes().all(|b| b.is_ascii_uppercase())
            || unit == "XXX"
            || currency.as_ref().is_some_and(|c| c != &unit)
        {
            return Err(INVALID);
        }
        currency = Some(unit);
        let cost = amount.parse::<i64>().map_err(|_| INVALID)?;
        if cost.unsigned_abs() > i64::MAX as u64 / 14
            || days[14 - offset as usize].replace(cost).is_some()
        {
            return Err(INVALID);
        }
    }
    Ok(json!({"currency":currency.as_deref().unwrap_or("XXX"),"estimated":true,"daily_micro":days}))
}

async fn snapshot(
    client: &Client,
    labels: &Labels,
    end: NaiveDate,
    query: Option<Value>,
    fetch: impl AsyncFn(RequestBuilder) -> Result<Value>,
) -> Result<Value> {
    let cpu = usage(client, labels, end, "cpu", &fetch).await?;
    let memory = usage(client, labels, end, "memory", &fetch).await?;
    let run = labels.contains_key("service_name");
    let platform = if run { "cloud-run" } else { "gke" };
    let (scope, cost) = if let Some(query) = query {
        let url = format!(
            "https://bigquery.googleapis.com/bigquery/v2/projects/{}/queries",
            labels["project_id"]
        );
        let data = fetch(client.post(url).json(&query)).await?;
        (
            if run { "service" } else { "namespace" },
            billing_result(data, end)?,
        )
    } else {
        ("usage-only", Value::Null)
    };
    Ok(
        json!({"schema":"cce-finops/1","platform":platform,"end_exclusive":end.to_string(),
              "scope":scope,"cost":cost,"cpu":cpu,"memory":memory}),
    )
}

pub(super) async fn collect(platform: &str, billing: bool, end: NaiveDate) -> Result<Value> {
    let mut labels = Labels::from([
        ("project_id", setting("CCE_GCP_PROJECT", PROJECT)?),
        ("location", setting("CCE_GCP_LOCATION", NAME)?),
    ]);
    match platform {
        "cloud-run" => {
            labels.insert("service_name", setting("CCE_GCP_SERVICE", NAME)?);
        }
        "gke" => {
            labels.insert("cluster_name", setting("CCE_GCP_CLUSTER", NAME)?);
            labels.insert("namespace_name", setting("CCE_GCP_NAMESPACE", NAME)?);
        }
        _ => return Err(INVALID),
    }
    let mut scopes = vec!["https://www.googleapis.com/auth/monitoring.read"];
    let query = if billing {
        scopes.push("https://www.googleapis.com/auth/bigquery");
        let table = setting("CCE_GCP_BILLING_TABLE", TABLE)?;
        let location = setting("CCE_GCP_BILLING_LOCATION", r"[A-Za-z0-9-]{2,40}")?;
        Some(billing_query(&labels, end, &table, &location)?)
    } else {
        None
    };
    let credentials = Builder::default()
        .with_scopes(scopes)
        .build()
        .map_err(|_| AUTH)?;
    let client = Client::builder()
        .https_only(true)
        .redirect(reqwest::redirect::Policy::none())
        .retry(reqwest::retry::never())
        .timeout(Duration::from_secs(35))
        .build()
        .map_err(|_| REQUEST)?;
    snapshot(&client, &labels, end, query, async |req| {
        request(req, &credentials).await
    })
    .await
}

#[cfg(test)]
mod tests;
