//! Read ECS service metrics without exporting resource identifiers.
//! 리소스 식별자를 내보내지 않고 ECS 서비스 지표를 조회한다.

use super::summarize;
use aws_sdk_cloudwatch::{
    Client as CloudWatch,
    primitives::DateTime,
    types::{Datapoint, Dimension, StandardUnit, Statistic},
};
use aws_sdk_computeoptimizer::{
    operation::get_ecs_service_recommendations::GetEcsServiceRecommendationsOutput, types::Currency,
};
use aws_sdk_ecs::{operation::describe_services::DescribeServicesOutput, types::Service};
use chrono::{NaiveDate, NaiveTime};
use rust_decimal::{Decimal, RoundingStrategy, prelude::ToPrimitive};
use serde_json::{Value, json};
use std::collections::BTreeMap;

const INVALID_SERVICE: &str = "ECS 서비스의 계정, 리전, 클러스터와 활성 상태를 확인하세요.";
const INVALID_POINT: &str = "CloudWatch 관측 시각, 단위 또는 수치가 올바르지 않습니다.";
const INVALID_REC: &str = "Compute Optimizer 권고의 대상과 응답 형식을 확인하세요.";
const WEEK: i64 = 7 * 24 * 3600;

fn verified_service<'a>(
    output: &'a DescribeServicesOutput,
    account: &str,
    region: &str,
    cluster: &str,
    name: &str,
) -> Result<&'a Service, &'static str> {
    let [service] = output.services() else {
        return Err(INVALID_SERVICE);
    };
    let prefix = format!("arn:aws:ecs:{region}:{account}");
    let arn = service.service_arn().ok_or(INVALID_SERVICE)?;
    if !output.failures().is_empty()
        || service.service_name() != Some(name)
        || service.status() != Some("ACTIVE")
        || service.cluster_arn() != Some(format!("{prefix}:cluster/{cluster}").as_str())
        || (arn != format!("{prefix}:service/{cluster}/{name}")
            && arn != format!("{prefix}:service/{name}"))
        || service.desired_count() < 0
        || service.running_count() < 0
    {
        return Err(INVALID_SERVICE);
    }
    Ok(service)
}

fn capacity(service: &Service) -> (&'static str, bool) {
    // An inactive provider does not contribute to the configured workload.
    // 기본 수량과 가중치가 모두 0인 공급자는 배치 전략에서 제외한다.
    let mut providers = service
        .capacity_provider_strategy()
        .iter()
        .filter(|item| item.base() > 0 || item.weight() > 0)
        .map(|item| item.capacity_provider())
        .peekable();
    if providers.peek().is_none() {
        return match service.launch_type().map(|kind| kind.as_str()) {
            Some("FARGATE") => ("FARGATE", false),
            Some("EC2") => ("EC2", false),
            _ => ("OTHER", false),
        };
    }
    let mut spot = false;
    for name in providers {
        match name {
            "FARGATE" => (),
            "FARGATE_SPOT" => spot = true,
            _ => return ("OTHER", false),
        }
    }
    ("FARGATE", spot)
}

fn hundredths(value: f64) -> Option<u64> {
    if !(0.0..=1_000_000_000.0).contains(&value) {
        return None;
    }
    let scaled = Decimal::try_from(value).ok()? * Decimal::from(100);
    scaled
        .round_dp_with_strategy(0, RoundingStrategy::MidpointAwayFromZero)
        .to_u64()
}

fn usage(points: &[Datapoint], end: i64) -> Result<Value, &'static str> {
    let mut hours = BTreeMap::new();
    for point in points {
        let timestamp = point.timestamp().ok_or(INVALID_POINT)?;
        let hour = timestamp.secs();
        if !(end - WEEK..end).contains(&hour)
            || hour % 3600 != 0
            || timestamp.subsec_nanos() != 0
            || point.unit() != Some(&StandardUnit::Percent)
        {
            return Err(INVALID_POINT);
        }
        let avg = point.average().and_then(hundredths).ok_or(INVALID_POINT)?;
        let peak = point.maximum().and_then(hundredths).ok_or(INVALID_POINT)?;
        if avg > peak || peak > u64::from(u32::MAX) || hours.insert(hour, (avg, peak)).is_some() {
            return Err(INVALID_POINT);
        }
    }
    Ok(summarize(hours.into_values().collect()))
}

async fn metric(
    client: &CloudWatch,
    cluster: &str,
    name: &str,
    end: i64,
    metric: &str,
) -> Result<Value, &'static str> {
    let output = client
        .get_metric_statistics()
        .namespace("AWS/ECS")
        .metric_name(metric)
        .dimensions(
            Dimension::builder()
                .name("ClusterName")
                .value(cluster)
                .build(),
        )
        .dimensions(Dimension::builder().name("ServiceName").value(name).build())
        .start_time(DateTime::from_secs(end - WEEK))
        .end_time(DateTime::from_secs(end))
        .period(3600)
        .statistics(Statistic::Average)
        .statistics(Statistic::Maximum)
        .send()
        .await
        .map_err(|_| "CloudWatch GetMetricStatistics 호출에 실패했습니다.")?;
    usage(output.datapoints.as_deref().ok_or(INVALID_POINT)?, end)
}

fn recommendation(
    output: &GetEcsServiceRecommendationsOutput,
    account: &str,
    service: &Service,
) -> Result<Value, &'static str> {
    if !output.errors().is_empty() || output.next_token().is_some() {
        return Err(INVALID_REC);
    }
    let row = match output.ecs_service_recommendations.as_deref() {
        Some([]) => return Ok(json!({"finding": "Unavailable"})),
        Some([row]) => row,
        _ => return Err(INVALID_REC),
    };
    if row.account_id() != Some(account) || row.service_arn() != service.service_arn() {
        return Err(INVALID_REC);
    }
    let current = row.current_service_configuration().ok_or(INVALID_REC)?;
    // Only present options for the task definition currently deployed.
    // 현재 배포된 태스크 정의에 해당하는 권고만 표시한다.
    if current.task_definition_arn() != Some(service.task_definition().ok_or(INVALID_REC)?) {
        return Ok(json!({"finding": "Stale"}));
    }
    let seconds = row.last_refresh_timestamp().ok_or(INVALID_REC)?.secs();
    let refreshed = chrono::DateTime::from_timestamp(seconds, 0)
        .ok_or(INVALID_REC)?
        .date_naive();
    let finding = row.finding().ok_or(INVALID_REC)?.as_str();
    if !matches!(
        finding,
        "Optimized" | "Overprovisioned" | "Underprovisioned"
    ) {
        return Err(INVALID_REC);
    }
    let mut result = json!({"finding": finding, "refreshed": refreshed.to_string()});
    if let Some(option) = row.service_recommendation_options().first() {
        for (key, value) in [
            ("cpu_units", option.cpu()),
            ("memory_mib", option.memory()),
            ("current_cpu_units", current.cpu()),
            ("current_memory_mib", current.memory()),
        ] {
            result[key] = json!(value.filter(|n| *n > 0).ok_or(INVALID_REC)?);
        }
        if let Some(savings) = option
            .savings_opportunity_after_discounts()
            .and_then(|s| s.estimated_monthly_savings())
        {
            if savings.currency() != Some(&Currency::Usd) {
                return Err(INVALID_REC);
            }
            result["monthly_savings_cents"] =
                json!(hundredths(savings.value()).ok_or(INVALID_REC)?);
        }
    }
    Ok(result)
}

pub(super) async fn collect(
    config: &aws_config::SdkConfig,
    account: &str,
    region: &str,
    cluster: String,
    name: String,
    end: NaiveDate,
    optimizer: bool,
) -> Result<Value, &'static str> {
    let output = aws_sdk_ecs::Client::new(config)
        .describe_services()
        .cluster(&cluster)
        .services(&name)
        .send()
        .await
        .map_err(|_| "ECS DescribeServices 호출에 실패했습니다.")?;
    let service = verified_service(&output, account, region, &cluster, &name)?;
    let (launch, spot) = capacity(service);
    let optimizer = if optimizer {
        if launch != "FARGATE" {
            return Err("Compute Optimizer는 Fargate 서비스만 지정하세요.");
        }
        let response = aws_sdk_computeoptimizer::Client::new(config)
            .get_ecs_service_recommendations()
            .service_arns(service.service_arn().ok_or(INVALID_SERVICE)?)
            .send()
            .await
            .map_err(|_| "Compute Optimizer GetECSServiceRecommendations 호출에 실패했습니다.")?;
        recommendation(&response, account, service)?
    } else {
        Value::Null
    };
    let stop = end.and_time(NaiveTime::MIN).and_utc().timestamp();
    let cw = CloudWatch::new(config);
    let cpu = metric(&cw, &cluster, &name, stop, "CPUUtilization").await?;
    let memory = metric(&cw, &cluster, &name, stop, "MemoryUtilization").await?;
    Ok(json!({
        "schema": "cce-finops/1", "platform": "ecs", "end_exclusive": end.to_string(),
        "scope": "usage-only", "cost": null, "optimizer": optimizer, "cpu": cpu, "memory": memory,
        "ecs": {"launch": launch, "spot_configured": spot,
            "desired": service.desired_count(), "running": service.running_count()}
    }))
}

#[cfg(test)]
mod tests;
