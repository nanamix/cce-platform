//! Cost Explorer aggregates. No account IDs, tags, or usage types leave this module.
//! Cost Explorer 집계 결과에서 계정 ID, 태그, 사용 유형을 제외한다.
use aws_sdk_costexplorer::{
    Client,
    operation::get_savings_plans_purchase_recommendation::GetSavingsPlansPurchaseRecommendationOutput,
    types::{
        AccountScope, DateInterval, Dimension, DimensionValues, Expression, Granularity,
        GroupDefinition, GroupDefinitionType, LookbackPeriodInDays, MatchOption, PaymentOption,
        ResultByTime, SavingsPlansCoverage, SavingsPlansUtilization, SupportedSavingsPlansType,
        TagValues, TermInYears,
    },
};
use chrono::{DateTime, Days, NaiveDate, Utc};
use rust_decimal::{Decimal, RoundingStrategy, prelude::ToPrimitive};
use serde_json::{Value, json};
use std::collections::HashSet;

type Result<T> = std::result::Result<T, &'static str>;
const INVALID: &str = "Cost Explorer 응답의 기간, 통화, 중복 항목과 금액을 확인하세요.";
const PAGING: &str = "Cost Explorer 페이지가 중복되거나 10페이지를 초과했습니다.";
const METRIC: &str = "AmortizedCost";

fn amount(raw: Option<&str>) -> Result<Decimal> {
    let n = raw
        .ok_or(INVALID)?
        .parse::<Decimal>()
        .map_err(|_| INVALID)?;
    if n.abs() > Decimal::from(1_000_000_000) {
        return Err(INVALID);
    }
    Ok(n)
}

fn nonnegative(raw: Option<&str>) -> Result<Decimal> {
    let n = amount(raw)?;
    if n < Decimal::ZERO {
        return Err(INVALID);
    }
    Ok(n)
}

fn micro(n: Decimal) -> Result<i64> {
    n.checked_mul(Decimal::from(1_000_000))
        .ok_or(INVALID)?
        .round_dp_with_strategy(0, RoundingStrategy::MidpointAwayFromZero)
        .to_i64()
        .ok_or(INVALID)
}

fn period(start: NaiveDate, end: NaiveDate) -> Result<DateInterval> {
    DateInterval::builder()
        .start(start.to_string())
        .end(end.to_string())
        .build()
        .map_err(|_| INVALID)
}

fn day_index(row: Option<&DateInterval>, start: NaiveDate, days: usize) -> Result<usize> {
    let period = row.ok_or(INVALID)?;
    let date = period.start().parse::<NaiveDate>().map_err(|_| INVALID)?;
    let index = usize::try_from((date - start).num_days()).map_err(|_| INVALID)?;
    if index >= days
        || period.start() != date.to_string()
        || period.end() != date.succ_opt().ok_or(INVALID)?.to_string()
    {
        return Err(INVALID);
    }
    Ok(index)
}

fn dimension(key: Dimension, value: &str) -> Expression {
    Expression::builder()
        .dimensions(DimensionValues::builder().key(key).values(value).build())
        .build()
}

fn ecs_filter(account: &str, region: &str, tag: Option<(&str, &str)>) -> Expression {
    let mut filter = Expression::builder()
        .and(dimension(Dimension::LinkedAccount, account))
        .and(dimension(Dimension::Region, region))
        .and(dimension(
            Dimension::Service,
            "Amazon Elastic Container Service",
        ));
    if let Some((key, value)) = tag {
        let tags = TagValues::builder()
            .key(key)
            .values(value)
            .match_options(MatchOption::Equals)
            .build();
        filter = filter.and(Expression::builder().tags(tags).build());
    }
    filter.build()
}

fn next_page(token: Option<String>, seen: &mut HashSet<String>) -> Result<Option<String>> {
    let token = token.filter(|t| !t.is_empty());
    if token.as_ref().is_some_and(|t| !seen.insert(t.clone())) {
        return Err(PAGING);
    }
    Ok(token)
}

#[derive(Default)]
struct DailyCosts {
    amounts: [Option<Decimal>; 14],
    seen: HashSet<(usize, String)>,
    estimated: bool,
}

impl DailyCosts {
    fn add(&mut self, start: NaiveDate, row: &ResultByTime) -> Result<()> {
        let day = day_index(row.time_period(), start, self.amounts.len())?;
        self.estimated |= row.estimated();
        for group in row.groups.as_ref().ok_or(INVALID)? {
            let [key] = group.keys() else {
                return Err(INVALID);
            };
            let metric = group.metrics().and_then(|m| m.get(METRIC)).ok_or(INVALID)?;
            if key.is_empty()
                || !self.seen.insert((day, key.clone()))
                || metric.unit() != Some("USD")
            {
                return Err(INVALID);
            }
            let sum = self.amounts[day].get_or_insert(Decimal::ZERO);
            *sum = sum.checked_add(amount(metric.amount())?).ok_or(INVALID)?;
        }
        Ok(())
    }

    fn finish(self) -> Result<Value> {
        // Round after combining all pages. Preserve missing days and credits.
        // 전체 페이지를 합산한 뒤 반올림하며 누락 일자와 크레딧을 보존한다.
        let daily = self
            .amounts
            .into_iter()
            .map(|day| day.map(micro).transpose())
            .collect::<Result<Vec<_>>>()?;
        Ok(json!({"daily_micro":daily,"estimated":self.estimated,"currency":"USD"}))
    }
}

pub(super) async fn costs(
    client: &Client,
    account: &str,
    region: &str,
    end: NaiveDate,
    tag: Option<(&str, &str)>,
) -> Result<Value> {
    let start = end.checked_sub_days(Days::new(14)).ok_or(INVALID)?;
    let request = client
        .get_cost_and_usage()
        .time_period(period(start, end)?)
        .granularity(Granularity::Daily)
        .metrics(METRIC)
        .filter(ecs_filter(account, region, tag))
        .group_by(
            GroupDefinition::builder()
                .r#type(GroupDefinitionType::Dimension)
                .key("USAGE_TYPE")
                .build(),
        );
    let mut days = DailyCosts::default();
    let mut next = None;
    let mut seen = HashSet::new();
    for _ in 0..10 {
        let page = request
            .clone()
            .set_next_page_token(next)
            .send()
            .await
            .map_err(|_| "Cost Explorer의 ECS 비용 조회에 실패했습니다.")?;
        for row in page.results_by_time.as_ref().ok_or(INVALID)? {
            days.add(start, row)?;
        }
        next = next_page(page.next_page_token, &mut seen)?;
        if next.is_none() {
            return days.finish();
        }
    }
    Err(PAGING)
}

#[derive(Default)]
struct WeeklyCoverage {
    seen: HashSet<usize>,
    covered: Decimal,
    on_demand: Decimal,
}

impl WeeklyCoverage {
    fn add(&mut self, start: NaiveDate, row: &SavingsPlansCoverage) -> Result<()> {
        let day = day_index(row.time_period(), start, 7)?;
        if !self.seen.insert(day) {
            return Err(INVALID);
        }
        let data = row.coverage().ok_or(INVALID)?;
        self.covered = self
            .covered
            .checked_add(nonnegative(data.spend_covered_by_savings_plans())?)
            .ok_or(INVALID)?;
        self.on_demand = self
            .on_demand
            .checked_add(nonnegative(data.on_demand_cost())?)
            .ok_or(INVALID)?;
        Ok(())
    }

    fn finish(self) -> Result<Value> {
        if self.seen.len() != 7 {
            return Ok(Value::Null);
        }
        let limit = Decimal::from(1_000_000_000);
        if self.covered.max(self.on_demand) > limit {
            return Err(INVALID);
        }
        Ok(json!({"covered_micro":micro(self.covered)?, "on_demand_micro":micro(self.on_demand)?}))
    }
}

async fn coverage(
    client: &Client,
    scope: Expression,
    start: NaiveDate,
    end: NaiveDate,
) -> Result<Value> {
    let request = client
        .get_savings_plans_coverage()
        .time_period(period(start, end)?)
        .granularity(Granularity::Daily)
        .filter(scope);
    let mut totals = WeeklyCoverage::default();
    let mut seen = HashSet::new();
    let mut next = None;
    for _ in 0..10 {
        let page = request
            .clone()
            .set_next_token(next)
            .send()
            .await
            .map_err(|_| "Savings Plans 충당률 조회에 실패했습니다.")?;
        for row in page.savings_plans_coverages() {
            totals.add(start, row)?;
        }
        next = next_page(page.next_token, &mut seen)?;
        if next.is_none() {
            return totals.finish();
        }
    }
    Err(PAGING)
}

fn commitment(usage: Option<&SavingsPlansUtilization>) -> Result<Value> {
    let Some(data) = usage else {
        return Ok(Value::Null);
    };
    let used = nonnegative(data.used_commitment())?;
    let total = nonnegative(data.total_commitment())?;
    if used > total {
        return Err(INVALID);
    }
    Ok(json!({"used_micro":micro(used)?, "total_micro":micro(total)?}))
}

fn purchase(
    response: &GetSavingsPlansPurchaseRecommendationOutput,
    account: &str,
) -> Result<Value> {
    if response.next_page_token().is_some_and(|s| !s.is_empty()) {
        return Err(INVALID);
    }
    let rec = response
        .savings_plans_purchase_recommendation()
        .ok_or(INVALID)?;
    let row = match rec.savings_plans_purchase_recommendation_details() {
        [] => return Ok(Value::Null),
        [row] => row,
        _ => return Err(INVALID),
    };
    if rec.account_scope() != Some(&AccountScope::Linked)
        || rec.savings_plans_type() != Some(&SupportedSavingsPlansType::ComputeSp)
        || rec.term_in_years() != Some(&TermInYears::OneYear)
        || rec.payment_option() != Some(&PaymentOption::NoUpfront)
        || rec.lookback_period_in_days() != Some(&LookbackPeriodInDays::ThirtyDays)
        || row.account_id() != Some(account)
        || row.currency_code() != Some("USD")
    {
        return Err(INVALID);
    }
    let stamp = response
        .metadata()
        .and_then(|m| m.generation_timestamp())
        .ok_or(INVALID)?;
    let generated = DateTime::parse_from_rfc3339(stamp)
        .map_err(|_| INVALID)?
        .with_timezone(&Utc)
        .date_naive();
    let before = nonnegative(row.estimated_on_demand_cost_with_current_commitment())?;
    let after = nonnegative(row.estimated_on_demand_cost())?;
    if after > before {
        return Err(INVALID);
    }
    let hourly = nonnegative(row.hourly_commitment_to_purchase())?;
    Ok(json!({
        "generated": generated.to_string(),
        "hourly_micro": micro(hourly)?,
        "before_micro": micro(before)?,
        "after_micro": micro(after)?,
    }))
}

pub(super) async fn plans(
    client: &Client,
    account: &str,
    end: NaiveDate,
    target: Option<u8>,
) -> Result<Value> {
    if target.is_some_and(|t| !(1..=100).contains(&t)) {
        return Err("목표 충당률은 1~100%로 지정하세요.");
    }
    let start = end.checked_sub_days(Days::new(7)).ok_or(INVALID)?;
    // All three queries use the linked account, independent of ECS filters.
    // 세 조회 모두 ECS 필터와 무관하게 연결 계정 전체를 대상으로 한다.
    let scope = dimension(Dimension::LinkedAccount, account);
    let usage = client
        .get_savings_plans_utilization()
        .time_period(period(start, end)?)
        .granularity(Granularity::Daily)
        .filter(scope.clone())
        .send()
        .await
        .map_err(|_| "Savings Plans 이용률 조회에 실패했습니다.")?;
    let commitment = commitment(usage.total().and_then(|t| t.utilization()))?;
    let coverage = coverage(client, scope.clone(), start, end).await?;
    let rec = client
        .get_savings_plans_purchase_recommendation()
        .filter(scope)
        .account_scope(AccountScope::Linked)
        .savings_plans_type(SupportedSavingsPlansType::ComputeSp)
        .term_in_years(TermInYears::OneYear)
        .payment_option(PaymentOption::NoUpfront)
        .lookback_period_in_days(LookbackPeriodInDays::ThirtyDays)
        .send()
        .await
        .map_err(|_| "Compute Savings Plans 구매 권고 조회에 실패했습니다.")?;
    Ok(json!({
        "commitment": commitment,
        "coverage": coverage,
        "target_percent": target,
        "purchase": purchase(&rec,account)?,
    }))
}

#[cfg(test)]
mod tests;
