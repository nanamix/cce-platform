use crate::metrics::{METRICS, NVD, SECURITY_HUB};
use chrono::{DateTime, FixedOffset};
use std::collections::BTreeMap;

pub struct Snapshot {
    pub security_hub: bool,
    pub at: i64,
    pub(crate) scope: String,
    pub values: BTreeMap<&'static str, i64>,
}

pub fn kst(seconds: i64) -> String {
    if seconds == 0 {
        return "미동기화".into();
    }
    DateTime::from_timestamp(seconds, 0)
        .expect("validated timestamp")
        .with_timezone(&FixedOffset::east_opt(9 * 3600).unwrap())
        .format("%Y-%m-%d %H:%M:%S")
        .to_string()
}

fn number(raw: &str) -> Result<i64, &'static str> {
    if !raw.bytes().all(|c| c.is_ascii_digit()) {
        return Err("음수가 아닌 정수가 필요합니다.");
    }
    raw.parse()
        .map_err(|_| "지표 값은 64비트 부호 있는 정수의 범위 내에 있어야 합니다.")
}

impl Snapshot {
    // Accept only the label-free, integer gauge subset emitted by CCE. / CCE가 출력한 레이블 없는 정수형 게이지만 허용한다.
    pub fn parse(data: &str) -> Result<Self, &'static str> {
        let mut lines = data.lines();
        let (header, fields) = lines
            .next()
            .and_then(|s| s.strip_prefix("# "))
            .and_then(|s| s.split_once(' '))
            .ok_or("CCE-OPS 헤더가 필요합니다.")?;
        let security_hub = match header {
            "CCE-OPS/1" => false,
            "CCE-OPS/2" => true,
            _ => return Err("지원하지 않는 집계 버전입니다."),
        };
        let extra = if security_hub { SECURITY_HUB } else { &[] };
        let (stamp, scope) = fields
            .split_once(' ')
            .ok_or("집계 시각과 범위가 필요합니다.")?;
        if scope.len() != 32 || !scope.bytes().all(|b| b.is_ascii_hexdigit()) {
            return Err("집계 범위가 올바르지 않습니다.");
        }
        let at = number(stamp)?;
        if !(1..=253_402_268_399).contains(&at) {
            return Err("집계 시각이 올바르지 않습니다.");
        }
        let mut values = BTreeMap::new();
        for line in lines {
            if line.is_empty() || line.starts_with("# HELP ") || line.starts_with("# TYPE ") {
                continue;
            }
            let (name, raw) = line.split_once(' ').ok_or("지표 형식 오류입니다.")?;
            let metric = METRICS
                .iter()
                .chain(extra)
                .find(|m| m.key == name)
                .ok_or("현재 입력 버전에서 지원하지 않는 지표입니다.")?;
            if values.insert(metric.key, number(raw)?).is_some() {
                return Err("중복 지표입니다. 한 번에 한 집계만 입력하세요.");
            }
        }
        if values.len() != METRICS.len() + extra.len() {
            return Err("필수 지표가 누락되었습니다.");
        }
        if security_hub {
            let subtotal = i128::from(values["cce_securityhub_critical"])
                + i128::from(values["cce_securityhub_high"])
                + i128::from(values["cce_securityhub_unclassified"]);
            if subtotal > i128::from(values["cce_securityhub_open"]) {
                return Err("AWS 심각도별 합계가 미해결 건수보다 큽니다.");
            }
        }
        let active = values["cce_findings_active"];
        let sla: i128 = values
            .iter()
            .filter(|(k, _)| k.starts_with("cce_findings_sla_"))
            .map(|(_, n)| i128::from(*n))
            .sum();
        if sla > i128::from(active)
            || values
                .iter()
                .any(|(k, n)| k.starts_with("cce_findings_") && *n > active)
            || values["cce_patches_expired"] > values["cce_patches_pending"]
            || values[NVD] > at
        {
            return Err("집계 간 건수 또는 동기화 시각이 모순됩니다.");
        }
        Ok(Self {
            security_hub,
            at,
            scope: scope.into(),
            values,
        })
    }

    pub fn check_baseline(&self, old: &Self) -> Result<(), &'static str> {
        if self.security_hub != old.security_hub || self.scope != old.scope {
            return Err("집계 범위가 다릅니다. 부서, 세션 키와 AWS 계정·리전을 확인하세요.");
        }
        if old.at >= self.at {
            return Err("비교 파일은 현재 집계보다 앞선 시각이어야 합니다.");
        }
        Ok(())
    }

    pub fn check_age(&self, now: i64) -> Result<(), &'static str> {
        let kst_day = |time| (time + 9 * 3600) / 86_400;
        if self.at > now || kst_day(self.at) != kst_day(now) {
            return Err("점검에는 한국 시간 오늘, 현재 시각까지의 집계가 필요합니다.");
        }
        Ok(())
    }
}
