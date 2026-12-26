use super::*;
use metrics::{Level, METRICS, NVD};
use report::Report;

const INPUT: &str = include_str!("demo/current.txt");
const OLD: &str = include_str!("demo/baseline.txt");

#[test]
fn rejects_partial_mixed_and_invalid_samples() {
    for data in [
        String::new(),
        INPUT.replace("CCE-OPS/2", "CCE-OPS/3"),
        INPUT.replace("CCE-OPS/2", "CCE-OPS/1"),
        INPUT.replace("cce_securityhub_high 3", ""),
        INPUT.replace("cce_assets 48", ""),
        INPUT.replace("cce_assets 48", "cce_assets{host=\"hidden\"} 1"),
        format!("{INPUT}cce_assets 2"),
        format!("{INPUT}{INPUT}"),
        format!("{INPUT}cce_unknown 0"),
        INPUT.replace("cce_assets 48", "cce_assets -1"),
        INPUT.replace("cce_assets 48", "cce_assets NaN"),
        INPUT.replace("cce_assets 48", "cce_assets 18446744073709551616"),
        INPUT.replace("1798243200", "9223372036854775807"),
    ] {
        assert!(Snapshot::parse(&data).is_err());
    }
}

#[test]
fn rejects_inconsistent_aggregates() {
    for (from, to) in [
        ("active 24", "active 17"),
        ("sla_today 4", "sla_today 9223372036854775807"),
        ("critical 1", "critical 25"),
        ("patches_expired 1", "patches_expired 8"),
        ("1798236000", "1798243201"),
        ("securityhub_open 18", "securityhub_open 3"),
    ] {
        assert!(Snapshot::parse(&INPUT.replace(from, to)).is_err());
    }
}

#[test]
fn same_scope_and_earlier_only() {
    let current = Snapshot::parse(INPUT).unwrap();
    let old = Snapshot::parse(OLD).unwrap();
    current.check_baseline(&old).unwrap();
    assert!(old.check_baseline(&current).is_err());
    assert!(current.check_baseline(&current).is_err());
    let other = Snapshot::parse(&OLD.replace("abcdef", "bbbbbb")).unwrap();
    assert!(current.check_baseline(&other).is_err());
}

#[test]
fn legacy_snapshot_cannot_be_compared_with_aws() {
    let data = OLD
        .split_once("cce_securityhub_")
        .unwrap()
        .0
        .replace("CCE-OPS/2", "CCE-OPS/1");
    let old = Snapshot::parse(&data).unwrap();
    let current = Snapshot::parse(INPUT).unwrap();
    assert!(current.check_baseline(&old).is_err());
    let report = Report::new(&old, None, false, old.at);
    assert!(report.html().contains("Security Hub 미수집"));
    assert_eq!(report.json()["security_hub"], false);
    assert!(
        report.json()["metrics"]
            .get("cce_securityhub_open")
            .is_none()
    );
}

#[test]
fn kst_midnight_invalidates_yesterday() {
    let current = Snapshot::parse(INPUT).unwrap();
    assert_eq!(snapshot::kst(current.at), "2026-12-26 09:00:00");
    let midnight = current.at + 15 * 3600;
    assert!(current.check_age(current.at - 1).is_err());
    current.check_age(midnight - 1).unwrap();
    assert!(current.check_age(midnight).is_err());
}

#[test]
fn nvd_age_at_check_time() {
    let mut current = Snapshot::parse(INPUT).unwrap();
    let now = current.at + 3600;
    for (through, block) in [(0, true), (now - 86400, false), (now - 86401, true)] {
        current.values.insert(NVD, through);
        let report = Report::new(&current, None, false, now);
        assert_eq!(
            report.json()["block"]
                .as_array()
                .unwrap()
                .contains(&serde_json::json!(NVD)),
            block
        );
    }
}

#[test]
fn catalog_is_not_asset_exposure() {
    let mut current = Snapshot::parse(INPUT).unwrap();
    current.values.insert("cce_findings_sla_overdue", 0);
    current.values.insert("cce_findings_critical", 0);
    assert!(!Report::new(&current, None, false, current.at).blocked());
    for (key, value) in [
        ("cce_assets", 0),
        ("cce_alerts_failed", 1),
        ("cce_findings_sla_overdue", 1),
        ("cce_findings_critical", 1),
    ] {
        let rule = METRICS.iter().find(|m| m.key == key).unwrap();
        assert!(rule.priority(value, current.at) == Level::Block);
    }
}

#[test]
fn renderers_keep_input_comments_and_scope_private() {
    let current = Snapshot::parse(&format!("{INPUT}# HELP <script>private</script>")).unwrap();
    let old = Snapshot::parse(OLD).unwrap();
    let report = Report::new(&current, Some(&old), true, current.at);
    let output = report.json();
    assert_eq!(output["delta"]["cce_findings_active"], -7);
    assert_eq!(output["delta"]["cce_patches_expired"], 1);
    assert_eq!(output["delta"]["cce_securityhub_critical"], -2);
    assert!(output["delta"].get(NVD).is_none());
    assert_eq!(report.html().matches("<progress ").count(), 5);
    for rendered in [report.html(), report.text(), output.to_string()] {
        assert!(!rendered.contains("private") && !rendered.contains("0123456789abcdef"));
    }
}

#[test]
fn demo_cannot_be_used_as_live_check() {
    assert!(Args::try_parse_from(["cce-ops", "--demo", "--check"]).is_err());
    assert!(Args::try_parse_from(["cce-ops"]).is_err());
}

const FINOPS: &str = include_str!("demo/ecs.json");

#[test]
fn finops_compares_complete_weeks_only() {
    let report = |s: &str| -> serde_json::Value {
        serde_json::from_str(&finops::render(s, true, Format::Json).unwrap()).unwrap()
    };
    let valid = report(FINOPS);
    assert_eq!(valid["current_micro"], 245_000_000);
    assert_eq!(valid["delta_micro"], 35_000_000);
    assert_eq!(valid["demo"], true);
    let incomplete = report(&FINOPS.replace("29000000", "null"));
    assert!(incomplete["previous_micro"].is_null() && incomplete["change_percent"].is_null());
    let mut zero: serde_json::Value = serde_json::from_str(FINOPS).unwrap();
    zero["cost"]["daily_micro"] = serde_json::json!([0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1, -3]);
    let result = report(&zero.to_string());
    assert_eq!(result["delta_micro"], 3);
    assert!(result["change_percent"].is_null());
}

#[test]
fn finops_rejects_invalid_fields_and_injection() {
    for s in [
        FINOPS.replace("USD", "EUR"),
        FINOPS.replace("USD", "<script>"),
        FINOPS.replace("2210", "9900"),
        FINOPS.replace("168", "169"),
        FINOPS.replace("29000000", "9223372036854775807"),
        FINOPS.replace("2026-12-20", "2026-02-30"),
        FINOPS.replace("FARGATE", "EC2"),
        FINOPS.replace("Overprovisioned", "<img>"),
        FINOPS.replace("\"schema\"", "\"name\":\"private\",\"schema\""),
        FINOPS.replace("\"tag\"", "\"namespace\""),
    ] {
        assert!(finops::render(&s, false, Format::Html).is_err());
    }
    assert!(Args::try_parse_from(["cce-ops", "--check", "--finops", "-"]).is_err());
    assert!(Args::try_parse_from(["cce-ops", "--finops", "-", "--baseline", "a"]).is_err());
}

#[test]
fn finops_html_marks_estimates_and_demo() {
    let page = finops::render(FINOPS, true, Format::Html).unwrap();
    for field in [
        "합성 예시",
        "월 예상 절감액 48.35 USD",
        "잠정 비용",
        "245.00 USD",
        "default-src 'none'",
    ] {
        assert!(page.contains(field));
    }
    let low = FINOPS.replace("\"running\":4", "\"running\":3");
    assert!(
        finops::render(&low, false, Format::Text)
            .unwrap()
            .contains("목표 수량에 미달")
    );
}

#[test]
fn savings_plans_separate_target_and_recommendation() {
    let parse = |s: &str| -> serde_json::Value {
        serde_json::from_str(&finops::render(s, true, Format::Json).unwrap()).unwrap()
    };
    let r = parse(FINOPS);
    let sp = &r["savings_plans"];
    assert_eq!(sp["utilization_percent"], 95.0);
    assert_eq!(sp["coverage_percent"], 75.0);
    assert_eq!(sp["target_gap_pp"], 15.0);
    assert_eq!(sp["target_conversion_percent"], 60.0);
    assert_eq!(sp["purchase_percent"], 70.0);
    let mut src = r["snapshot"].clone();
    src["savings_plans"]["purchase"] = serde_json::Value::Null;
    src["savings_plans"]["target_percent"] = 50.into();
    let no_rec = parse(&src.to_string());
    assert!(no_rec["savings_plans"]["purchase_percent"].is_null());
    assert_eq!(no_rec["savings_plans"]["target_gap_pp"], 0.0);
    src["savings_plans"]["coverage"] = serde_json::json!({"covered_micro":0,"on_demand_micro":0});
    assert!(parse(&src.to_string())["savings_plans"]["coverage_percent"].is_null());
    src["savings_plans"]["target_percent"] = 101.into();
    assert!(finops::render(&src.to_string(), false, Format::Text).is_err());
    src.as_object_mut().unwrap().remove("savings_plans");
    assert!(parse(&src.to_string()).get("savings_plans").is_none());
}
