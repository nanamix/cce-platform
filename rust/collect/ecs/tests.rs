use super::*;
use aws_sdk_computeoptimizer::types::{
    EcsEstimatedMonthlySavings, EcsSavingsOpportunityAfterDiscounts, EcsServiceRecommendation,
    EcsServiceRecommendationFinding, EcsServiceRecommendationOption, ServiceConfiguration,
};
use aws_sdk_ecs::types::{CapacityProviderStrategyItem, LaunchType};

const ACCOUNT: &str = "123456789012";
const REGION: &str = "ap-northeast-2";
const ARN: &str = "arn:aws:ecs:ap-northeast-2:123456789012:service/demo/api";

fn service() -> Service {
    Service::builder()
        .service_name("api")
        .service_arn(ARN)
        .cluster_arn("arn:aws:ecs:ap-northeast-2:123456789012:cluster/demo")
        .task_definition("example:42")
        .status("ACTIVE")
        .desired_count(2)
        .running_count(1)
        .capacity_provider_strategy(
            CapacityProviderStrategyItem::builder()
                .capacity_provider("FARGATE_SPOT")
                .weight(1)
                .build()
                .unwrap(),
        )
        .build()
}

#[test]
fn verifies_scope_and_rejects_ambiguous_responses() {
    let mut response = DescribeServicesOutput::builder()
        .services(service())
        .build();
    let row = verified_service(&response, ACCOUNT, REGION, "demo", "api").unwrap();
    assert_eq!(capacity(row), ("FARGATE", true));
    assert!(verified_service(&response, "123456789013", REGION, "demo", "api").is_err());
    assert!(verified_service(&response, ACCOUNT, REGION, "demo", "other").is_err());
    assert!(verified_service(&response, ACCOUNT, REGION, "other", "api").is_err());
    response.services.as_mut().unwrap().push(service());
    assert!(verified_service(&response, ACCOUNT, REGION, "demo", "api").is_err());
}

#[test]
fn zero_weight_spot_is_not_active() {
    let mut row = service();
    row.capacity_provider_strategy.as_mut().unwrap()[0].weight = 0;
    row.launch_type = Some(LaunchType::Ec2);
    assert_eq!(capacity(&row), ("EC2", false));
    row.capacity_provider_strategy.as_mut().unwrap()[0].base = 1;
    assert_eq!(capacity(&row), ("FARGATE", true));
}

fn point(hour: i64, average: f64) -> Datapoint {
    Datapoint::builder()
        .timestamp(DateTime::from_secs(hour * 3600))
        .unit(StandardUnit::Percent)
        .average(average)
        .maximum(120.25)
        .build()
}

#[test]
fn summarizes_unordered_hours_and_preserves_missing_usage() {
    let points: Vec<_> = (0..100).rev().map(|i| point(i, i as f64 + 1.0)).collect();
    assert_eq!(
        usage(&points, WEEK).unwrap(),
        json!({"hours": 100, "p95_bp": 9500, "peak_bp": 12025})
    );
    assert_eq!(usage(&[], WEEK).unwrap(), Value::Null);
    assert_eq!(hundredths(1.005), Some(101));
}

#[test]
fn rejects_duplicates_out_of_range_and_invalid_values() {
    assert!(usage(&[point(1, 10.0), point(1, 20.0)], WEEK).is_err());
    for p in [
        point(-1, 2.0),
        point(168, 5.0),
        point(10, f64::NAN),
        point(10, -2.0),
        point(2, 150.0),
    ] {
        assert!(usage(&[p], WEEK).is_err());
    }
    let mut invalid = point(2, 3.0);
    invalid.unit = Some(StandardUnit::Count);
    assert!(usage(&[invalid], WEEK).is_err());
}

fn recommendations() -> GetEcsServiceRecommendationsOutput {
    let savings = EcsEstimatedMonthlySavings::builder()
        .currency(Currency::Usd)
        .value(1.125)
        .build();
    let option = EcsServiceRecommendationOption::builder()
        .cpu(512)
        .memory(1024)
        .savings_opportunity_after_discounts(
            EcsSavingsOpportunityAfterDiscounts::builder()
                .estimated_monthly_savings(savings)
                .build(),
        )
        .build();
    let row = EcsServiceRecommendation::builder()
        .account_id(ACCOUNT)
        .service_arn(ARN)
        .current_service_configuration(
            ServiceConfiguration::builder()
                .task_definition_arn("example:42")
                .cpu(1024)
                .memory(2048)
                .build(),
        )
        .last_refresh_timestamp(DateTime::from_secs(1_735_689_600))
        .finding(EcsServiceRecommendationFinding::OverProvisioned)
        .service_recommendation_options(option)
        .build();
    GetEcsServiceRecommendationsOutput::builder()
        .ecs_service_recommendations(row)
        .build()
}

#[test]
fn matches_task_before_exposing_discounted_savings() {
    let mut row = service();
    let mut output = recommendations();
    assert_eq!(
        recommendation(&output, ACCOUNT, &row).unwrap(),
        json!({
            "finding": "Overprovisioned", "refreshed": "2025-01-01",
            "cpu_units": 512, "memory_mib": 1024, "current_cpu_units":1024,
            "current_memory_mib":2048, "monthly_savings_cents":113
        })
    );
    assert!(recommendation(&output, "123456789013", &row).is_err());
    row.task_definition = Some("example:43".into());
    assert_eq!(
        recommendation(&output, ACCOUNT, &row).unwrap(),
        json!({"finding":"Stale"})
    );
    output.ecs_service_recommendations = Some(Vec::new());
    assert_eq!(
        recommendation(&output, ACCOUNT, &row).unwrap(),
        json!({"finding":"Unavailable"})
    );
    output.next_token = Some("another-page".into());
    assert!(recommendation(&output, ACCOUNT, &row).is_err());
}
