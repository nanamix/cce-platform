use super::*;

fn end() -> NaiveDate {
    NaiveDate::from_ymd_opt(2026, 12, 20).unwrap()
}

fn labels(run: bool) -> Labels {
    let mut labels = Labels::from([
        ("project_id", "test-project".into()),
        ("location", "asia-northeast3".into()),
    ]);
    if run {
        labels.insert("service_name", "example-service".into());
    } else {
        labels.insert("namespace_name", "example-namespace".into());
        labels.insert("cluster_name", "example-cluster".into());
    }
    labels
}

fn page(stamp: &str, ratio: f64) -> Value {
    json!({"timeSeries":[{"points":[{"interval":{"endTime":stamp},"value":{"doubleValue":ratio}}]}]})
}

fn row(day: &str, currency: &str, amount: &str) -> Value {
    json!({"f":[{"v":day},{"v":currency},{"v":amount}]})
}

fn mock_page(builder: RequestBuilder, labels: &Labels, run: bool, billing: bool) -> Value {
    let req = builder.build().unwrap();
    let url = req.url();
    assert_eq!(url.scheme(), "https");
    if req.method() == http::Method::POST {
        assert!(billing);
        assert_eq!(url.host_str(), Some("bigquery.googleapis.com"));
        let bytes = req.body().unwrap().as_bytes().unwrap();
        let job: Value = serde_json::from_slice(bytes).unwrap();
        assert_eq!(job["maximumBytesBilled"], "1073741824");
        assert_eq!(job["parameterMode"], "NAMED");
        assert_eq!(job["location"], "US");
        let parameters = job["queryParameters"].as_array().unwrap();
        let mut expected = labels.clone();
        expected.insert("start_date", "2026-12-06".into());
        expected.insert("end_date", "2026-12-20".into());
        assert_eq!(parameters.len(), expected.len());
        let sql = job["query"].as_str().unwrap();
        for (name, value) in expected {
            assert!(sql.contains(&format!("@{name}")));
            assert!(
                parameters
                    .iter()
                    .any(|p| { p["name"] == name && p["parameterValue"]["value"] == value })
            );
        }
        assert!(sql.contains(if run {
            "resource.global_name"
        } else {
            "k8s-namespace"
        }));
        assert!(labels.values().all(|value| !sql.contains(value)));
        return json!({
            "jobComplete": true, "totalRows": "2",
            "rows": [row("2026-12-06", "KRW", "-9"), row("2026-12-19", "KRW", "0")]
        });
    }
    assert_eq!(req.method(), http::Method::GET);
    assert_eq!(url.host_str(), Some("monitoring.googleapis.com"));
    let params = url.query_pairs().collect::<BTreeMap<_, _>>();
    let align = if run {
        "ALIGN_PERCENTILE_95"
    } else {
        "ALIGN_MEAN"
    };
    assert_eq!(params["aggregation.perSeriesAligner"], align);
    assert_eq!(params["aggregation.crossSeriesReducer"], "REDUCE_MAX");
    assert_eq!(params["aggregation.alignmentPeriod"], "3600s");
    assert_eq!(params["interval.startTime"], "2026-12-13T00:00:00Z");
    assert_eq!(params["interval.endTime"], "2026-12-20T00:00:00Z");
    assert!(labels.values().all(|v| params["filter"].contains(v)));
    if params["filter"].contains("/memory/") {
        return json!({});
    }
    if params.contains_key("pageToken") {
        assert_eq!(params["pageToken"], "page+2");
        return page("2026-12-20T00:00:00Z", 1.23455);
    }
    let mut metrics = page("2026-12-13T01:00:00Z", 0.0);
    metrics["nextPageToken"] = json!("page+2");
    metrics
}

#[test]
fn scoped_requests_do_not_export_identifiers() {
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap();
    let table = "billing-project.dataset.gcp_billing_export_resource_v1_ABC_DEF";
    let client = Client::new();
    for run in [false, true] {
        let labels = labels(run);
        for billing in [false, true] {
            let query = billing.then(|| billing_query(&labels, end(), table, "US").unwrap());
            let fetch = async |builder| Ok(mock_page(builder, &labels, run, billing));
            let value = runtime
                .block_on(snapshot(&client, &labels, end(), query, fetch))
                .unwrap();
            assert_eq!(
                value["cpu"],
                json!({"hours":2,"p95_bp":12346,"peak_bp":12346})
            );
            assert!(value["memory"].is_null());
            assert!(
                labels
                    .values()
                    .all(|label| !value.to_string().contains(label))
            );
            if billing {
                assert_eq!(value["scope"], if run { "service" } else { "namespace" });
                assert_eq!(value["cost"]["currency"], "KRW");
                assert_eq!(value["cost"]["daily_micro"][0], -9);
                assert!(value["cost"]["daily_micro"][1].is_null());
                assert_eq!(value["cost"]["daily_micro"][13], 0);
            } else {
                assert_eq!(value["scope"], "usage-only");
                assert!(value["cost"].is_null());
            }
        }
    }
}

#[test]
fn reject_invalid_or_duplicate_hours() {
    let stop = end().and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp();
    let mut hours = BTreeMap::new();
    let stamp = "2026-12-20T00:00:00Z";
    append_page(page(stamp, 0.), stop, &mut hours).unwrap();
    for invalid in [
        page(stamp, 1.),
        page("2026-12-13T00:00:00Z", 0.),
        page("2026-12-20T01:00:00Z", 0.),
        page("2026-12-19T12:01:00Z", 0.),
        page("2026-12-19T12:00:00Z", -0.1),
        page("2026-12-19T12:00:00Z", 1e9),
        json!({"timeSeries":[{"points":[{}]}]}),
    ] {
        assert!(append_page(invalid, stop, &mut hours).is_err());
    }
}

#[test]
fn reject_partial_billing_and_conflicting_dates_or_units() {
    let first = row("2026-12-06", "USD", "120");
    for second in [
        first.clone(),
        row("2026-12-20", "USD", "120"),
        row("2026-12-19", "KRW", "120"),
        row("2026-12-19", "USD", "1.2"),
    ] {
        let data = json!({"jobComplete":true,"totalRows":"2","rows":[first,second]});
        assert!(billing_result(data, end()).is_err());
    }
    for invalid in [
        json!({"jobComplete":false}),
        json!({"jobComplete":true,"totalRows":"1","rows":[]}),
        json!({"jobComplete":true,"totalRows":"0","pageToken":"extra"}),
    ] {
        assert!(billing_result(invalid, end()).is_err());
    }
    for field in ["errors", "unreachable", "executionErrors", "error"] {
        assert_eq!(check_response(&json!({(field):["private"]})), Err(INVALID));
    }
}
