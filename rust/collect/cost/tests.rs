use super::*;
use aws_sdk_costexplorer::types::{
    Group, MetricValue, SavingsPlansCoverageData, SavingsPlansPurchaseRecommendation,
    SavingsPlansPurchaseRecommendationDetail, SavingsPlansPurchaseRecommendationMetadata,
};

const ACCOUNT: &str = "123456789012";

fn day() -> NaiveDate {
    NaiveDate::from_ymd_opt(2026, 12, 6).unwrap()
}

fn group(key: &str, raw: &str, unit: &str) -> ResultByTime {
    let metric = MetricValue::builder().amount(raw).unit(unit).build();
    ResultByTime::builder()
        .time_period(period(day(), day().succ_opt().unwrap()).unwrap())
        .estimated(true)
        .groups(Group::builder().keys(key).metrics(METRIC, metric).build())
        .build()
}

#[test]
fn filters_preserve_account_region_service_and_tag() {
    let expr = ecs_filter(
        ACCOUNT,
        "ap-northeast-2",
        Some(("CCEWorkload", "sample-web")),
    );
    let items = expr.and();
    assert_eq!(items.len(), 4);
    for (item, (key, expected)) in items.iter().zip([
        (Dimension::LinkedAccount, ACCOUNT),
        (Dimension::Region, "ap-northeast-2"),
        (Dimension::Service, "Amazon Elastic Container Service"),
    ]) {
        let d = item.dimensions().unwrap();
        assert_eq!(d.key(), Some(&key));
        assert_eq!(d.values(), [expected]);
    }
    let tag = items[3].tags().unwrap();
    assert_eq!(tag.key(), Some("CCEWorkload"));
    assert_eq!(tag.values(), ["sample-web"]);
    assert_eq!(tag.match_options(), [MatchOption::Equals]);
    assert_eq!(ecs_filter(ACCOUNT, "ap-northeast-2", None).and().len(), 3);
}

#[test]
fn cost_rounds_once_after_aggregation_and_retains_unknown_days() {
    let mut costs = DailyCosts::default();
    costs.add(day(), &group("cpu", "0.1234564", "USD")).unwrap();
    costs
        .add(day(), &group("memory", "0.0000002", "USD"))
        .unwrap();
    let result = costs.finish().unwrap();
    assert_eq!(result["daily_micro"][0], 123457);
    assert_eq!(result["daily_micro"].as_array().unwrap().len(), 14);
    assert!(result["daily_micro"][1].is_null());
    assert_eq!(result["estimated"], true);
    for (raw, expected) in [("-0.0000005", -1), ("0", 0), ("5e-7", 1)] {
        let mut costs = DailyCosts::default();
        costs.add(day(), &group("cpu", raw, "USD")).unwrap();
        assert_eq!(costs.finish().unwrap()["daily_micro"][0], expected);
    }
}

#[test]
fn repeated_tokens_and_bad_cost_rows_fail_closed() {
    let mut seen = HashSet::new();
    let token = Some("next".into());
    assert_eq!(next_page(token.clone(), &mut seen).unwrap(), token);
    assert_eq!(next_page(token, &mut seen), Err(PAGING));
    for (raw, unit) in [("NaN", "USD"), ("1", "EUR"), ("1000000001", "USD")] {
        assert!(
            DailyCosts::default()
                .add(day(), &group("cpu", raw, unit))
                .is_err()
        );
    }
    let mut costs = DailyCosts::default();
    let row = group("cpu", "1", "USD");
    costs.add(day(), &row).unwrap();
    assert!(costs.add(day(), &row).is_err());
    assert!(
        DailyCosts::default()
            .add(day().succ_opt().unwrap(), &row)
            .is_err()
    );
}

fn coverage_day(i: u64) -> SavingsPlansCoverage {
    let date = day() + Days::new(i);
    SavingsPlansCoverage::builder()
        .time_period(period(date, date.succ_opt().unwrap()).unwrap())
        .coverage(
            SavingsPlansCoverageData::builder()
                .spend_covered_by_savings_plans(if i == 0 { "10" } else { "0" })
                .on_demand_cost("5")
                .build(),
        )
        .build()
}

#[test]
fn weekly_coverage_requires_seven_unique_days() {
    let mut totals = WeeklyCoverage::default();
    for i in 0..7 {
        totals.add(day(), &coverage_day(i)).unwrap();
    }
    assert!(totals.add(day(), &coverage_day(0)).is_err());
    assert_eq!(
        totals.finish().unwrap(),
        json!({"covered_micro":10_000_000,"on_demand_micro":35_000_000})
    );
    assert!(WeeklyCoverage::default().finish().unwrap().is_null());
    assert!(
        WeeklyCoverage::default()
            .add(day(), &coverage_day(7))
            .is_err()
    );
}

#[test]
fn missing_and_inconsistent_utilization_are_distinct() {
    assert!(commitment(None).unwrap().is_null());
    let usage = SavingsPlansUtilization::builder()
        .used_commitment("10")
        .total_commitment("9")
        .build();
    assert!(commitment(Some(&usage)).is_err());
    let usage = SavingsPlansUtilization::builder()
        .used_commitment("0")
        .total_commitment("9")
        .build();
    assert_eq!(
        commitment(Some(&usage)).unwrap(),
        json!({"used_micro":0,"total_micro":9_000_000})
    );
}

fn recommendation(
    details: Vec<SavingsPlansPurchaseRecommendationDetail>,
) -> GetSavingsPlansPurchaseRecommendationOutput {
    let rec = SavingsPlansPurchaseRecommendation::builder()
        .account_scope(AccountScope::Linked)
        .savings_plans_type(SupportedSavingsPlansType::ComputeSp)
        .term_in_years(TermInYears::OneYear)
        .payment_option(PaymentOption::NoUpfront)
        .lookback_period_in_days(LookbackPeriodInDays::ThirtyDays)
        .set_savings_plans_purchase_recommendation_details(Some(details))
        .build();
    GetSavingsPlansPurchaseRecommendationOutput::builder()
        .metadata(
            SavingsPlansPurchaseRecommendationMetadata::builder()
                .generation_timestamp("2026-12-20T01:00:00+09:00")
                .build(),
        )
        .savings_plans_purchase_recommendation(rec)
        .build()
}

#[test]
fn recommendation_checks_linked_account_currency_and_terms() {
    let row = SavingsPlansPurchaseRecommendationDetail::builder()
        .account_id(ACCOUNT)
        .currency_code("USD")
        .estimated_on_demand_cost_with_current_commitment("100")
        .estimated_on_demand_cost("30")
        .hourly_commitment_to_purchase("0.123456");
    assert!(
        purchase(&recommendation(vec![]), ACCOUNT)
            .unwrap()
            .is_null()
    );
    let response = recommendation(vec![row.clone().build()]);
    assert_eq!(
        purchase(&response, ACCOUNT).unwrap(),
        json!({
            "generated":"2026-12-19","hourly_micro":123456,"before_micro":100_000_000,"after_micro":30_000_000
        })
    );
    assert!(purchase(&response, "000000000000").is_err());
    for invalid in [
        row.clone().currency_code("EUR"),
        row.clone().estimated_on_demand_cost("101"),
        row.clone().hourly_commitment_to_purchase("-1"),
    ] {
        assert!(purchase(&recommendation(vec![invalid.build()]), ACCOUNT).is_err());
    }
    assert!(
        purchase(
            &recommendation(vec![row.clone().build(), row.build()]),
            ACCOUNT
        )
        .is_err()
    );
    let mut foreign = response;
    foreign
        .savings_plans_purchase_recommendation
        .as_mut()
        .unwrap()
        .term_in_years = None;
    assert!(purchase(&foreign, ACCOUNT).is_err());
}
