//! Only aggregated, account- and region-scoped OCSF findings.
//! 계정과 리전을 제한한 OCSF 탐지 통계만 조회한다.
use aws_sdk_securityhub::types::{
    AllowedOperators, CompositeFilter, GroupByField, GroupByResult, GroupByRule, NumberFilter,
    OcsfFindingFilters, OcsfNumberField, OcsfNumberFilter, OcsfStringField, OcsfStringFilter,
    StringFilter, StringFilterComparison,
};
use std::collections::BTreeMap;

pub(super) type Counts = BTreeMap<&'static str, i64>;
const INVALID: &str = "Security Hub의 심각도별 통계가 올바르지 않습니다.";

fn rule(account: &str, region: &str) -> GroupByRule {
    let equals = |field, value: &str| {
        OcsfStringFilter::builder()
            .field_name(field)
            .filter(
                StringFilter::builder()
                    .comparison(StringFilterComparison::Equals)
                    .value(value)
                    .build(),
            )
            .build()
    };
    let status = |id| {
        OcsfNumberFilter::builder()
            .field_name(OcsfNumberField::StatusId)
            .filter(NumberFilter::builder().eq(id).build())
            .build()
    };
    let scope = CompositeFilter::builder()
        .operator(AllowedOperators::And)
        .string_filters(equals(OcsfStringField::CloudAccountUid, account))
        .string_filters(equals(OcsfStringField::CloudRegion, region))
        .build();
    let open = CompositeFilter::builder()
        .operator(AllowedOperators::Or)
        .number_filters(status(1.0))
        .number_filters(status(2.0))
        .build();
    GroupByRule::builder()
        .group_by_field(GroupByField::Severity)
        .filters(
            OcsfFindingFilters::builder()
                .composite_operator(AllowedOperators::And)
                .composite_filters(scope)
                .composite_filters(open)
                .build(),
        )
        .build()
}

fn summarize(groups: &[GroupByResult]) -> Result<Counts, &'static str> {
    let [group] = groups else { return Err(INVALID) };
    if group.group_by_field() != Some("severity") {
        return Err(INVALID);
    }
    let mut values = BTreeMap::new();
    for row in group.group_by_values.as_ref().ok_or(INVALID)? {
        let key = row.field_value().ok_or(INVALID)?.to_ascii_lowercase();
        let count = row.count().filter(|c| *c >= 0).ok_or(INVALID)?;
        if !matches!(
            key.as_str(),
            "critical"
                | "fatal"
                | "high"
                | "medium"
                | "low"
                | "informational"
                | "unknown"
                | "other"
        ) || values.insert(key, i64::from(count)).is_some()
        {
            return Err(INVALID);
        }
    }
    let get = |key: &str| values.get(key).copied().unwrap_or(0);
    Ok(BTreeMap::from([
        ("cce_securityhub_open", values.values().sum()),
        ("cce_securityhub_critical", get("critical") + get("fatal")),
        ("cce_securityhub_high", get("high")),
        (
            "cce_securityhub_unclassified",
            get("unknown") + get("other"),
        ),
    ]))
}

pub(super) async fn collect() -> Result<(String, Counts), &'static str> {
    let prefix = match std::env::var("CCE_TENANT_ID") {
        Err(std::env::VarError::NotPresent) => "CCE_SECURITY_HUB".to_owned(),
        _ => {
            let id = super::setting("CCE_TENANT_ID", r"[a-z][a-z0-9]{0,20}\.[a-z][a-z0-9]{0,20}")?;
            format!(
                "CCE_T_{}_SECURITY_HUB",
                id.to_ascii_uppercase().replace('.', "_")
            )
        }
    };
    let (config, account, region) = super::aws(&prefix).await?;
    let result = aws_sdk_securityhub::Client::new(&config)
        .get_finding_statistics_v2()
        .group_by_rules(rule(&account, &region))
        .max_statistic_results(400)
        .send()
        .await
        .map_err(|_| "Security Hub V2 통계 조회 권한과 대상 리전을 확인하세요.")?;
    Ok((
        format!("{account}:{region}"),
        summarize(result.group_by_results())?,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use aws_sdk_securityhub::types::GroupByValue;

    #[test]
    fn scope_and_open_statuses() {
        let rule = rule("123456789012", "ap-northeast-2");
        assert_eq!(rule.group_by_field().unwrap().as_str(), "severity");
        let filters = rule.filters().unwrap();
        assert_eq!(filters.composite_operator(), Some(&AllowedOperators::And));
        let [scope, open] = filters.composite_filters() else {
            panic!()
        };
        assert_eq!(scope.operator(), Some(&AllowedOperators::And));
        assert_eq!(open.operator(), Some(&AllowedOperators::Or));
        assert_eq!(
            scope
                .string_filters()
                .iter()
                .map(|f| (
                    f.field_name().unwrap().as_str(),
                    f.filter().unwrap().value().unwrap()
                ))
                .collect::<Vec<_>>(),
            [
                ("cloud.account.uid", "123456789012"),
                ("cloud.region", "ap-northeast-2")
            ]
        );
        assert_eq!(
            open.number_filters()
                .iter()
                .map(|f| f.filter().unwrap().eq().unwrap())
                .collect::<Vec<_>>(),
            [1.0, 2.0]
        );
    }

    #[test]
    fn reject_partial_groups() {
        let group = GroupByResult::builder().group_by_field("severity");
        assert!(summarize(&[]).is_err());
        assert!(summarize(&[group.clone().build()]).is_err());
        let parse = |rows: Vec<(&str, i32)>| {
            summarize(&[group
                .clone()
                .set_group_by_values(Some(
                    rows.into_iter()
                        .map(|(field, n)| {
                            GroupByValue::builder().field_value(field).count(n).build()
                        })
                        .collect(),
                ))
                .build()])
        };
        assert_eq!(parse(vec![]).unwrap()["cce_securityhub_open"], 0);
        assert!(parse(vec![("low", -1)]).is_err());
        assert!(parse(vec![("high", 1), ("High", 2)]).is_err());
        assert!(parse(vec![("new", 1)]).is_err());
        let counts = parse(vec![
            ("Fatal", 2),
            ("Critical", 3),
            ("High", 4),
            ("Unknown", 1),
            ("Other", 2),
            ("Low", 6),
        ])
        .unwrap();
        assert_eq!(counts["cce_securityhub_critical"], 5);
        assert_eq!(counts["cce_securityhub_open"], 18);
        assert_eq!(counts["cce_securityhub_unclassified"], 3);
    }
}
