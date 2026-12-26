//! Offline FinOps analysis. Only typed metrics and fixed labels reach the report. / 오프라인 FinOps 보고서에는 형식이 검증된 지표와 고정 레이블만 사용한다.
use crate::Format;
use chrono::{Days, NaiveDate};
use serde::{Deserialize, Serialize};
use serde_json::json;

const INVALID: &str = "FinOps 입력 형식과 기간, 통화, 지표 범위를 확인하세요.";

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Snapshot {
    schema: String,
    platform: String,
    end_exclusive: String,
    scope: String,
    cost: Option<Cost>,
    cpu: Option<Usage>,
    memory: Option<Usage>,
    ecs: Option<Ecs>,
    optimizer: Option<Optimizer>,
    #[serde(skip_serializing_if = "Option::is_none")]
    savings_plans: Option<SavingsPlans>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct SavingsPlans {
    commitment: Option<Commitment>,
    coverage: Option<Coverage>,
    target_percent: Option<u8>,
    purchase: Option<Purchase>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Commitment {
    used_micro: u64,
    total_micro: u64,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Coverage {
    covered_micro: u64,
    on_demand_micro: u64,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Purchase {
    generated: String,
    hourly_micro: u64,
    before_micro: u64,
    after_micro: u64,
}

fn percentage(part: u64, total: u64) -> Option<f64> {
    (total > 0).then(|| {
        let bp = (u128::from(part) * 10000 + u128::from(total) / 2) / u128::from(total);
        bp as f64 / 100.
    })
}

impl SavingsPlans {
    fn report(
        &self,
        rows: &mut Vec<(&'static str, String)>,
    ) -> Result<serde_json::Value, &'static str> {
        let pct = |p: Option<f64>| p.map_or_else(|| "산정 불가".into(), |n| format!("{n:.2}%"));
        rows.push((
            "Savings Plans",
            "연결 계정 전체 · 최근 7일 · ECS 서비스별 비용과 별도".into(),
        ));
        let utilization = if let Some(c) = &self.commitment {
            if c.used_micro > c.total_micro || c.total_micro > 1_000_000_000_000_000 {
                return Err(INVALID);
            }
            percentage(c.used_micro, c.total_micro)
        } else {
            None
        };
        rows.push(("약정 이용률", pct(utilization)));
        let (mut coverage, mut gap, mut conversion) = (None, None, None);
        if self.target_percent.is_some_and(|n| !(1..=100).contains(&n)) {
            return Err(INVALID);
        }
        if let Some(c) = &self.coverage {
            if c.covered_micro.max(c.on_demand_micro) > 1_000_000_000_000_000 {
                return Err(INVALID);
            }
            let total = c.covered_micro + c.on_demand_micro;
            coverage = percentage(c.covered_micro, total);
            if let Some(target) = self.target_percent {
                let extra = (total * u64::from(target)).saturating_sub(100 * c.covered_micro);
                gap = percentage(extra, total * 100);
                conversion = percentage(extra, c.on_demand_micro * 100);
            }
        }
        let uncovered = coverage.map(|n| ((100. - n) * 100.).round() / 100.);
        rows.push((
            "비용 충당률",
            format!("{} · 미충당 {}", pct(coverage), pct(uncovered)),
        ));
        if let Some(target) = self.target_percent {
            let text = gap.map_or_else(|| "산정 불가".into(), |n| format!("{n:.2}%p"));
            rows.push((
                "목표 충당 시나리오",
                format!(
                    "목표 {target}% · 추가 충당 폭 {text} · 미충당 비용 중 전환 비율 {}",
                    pct(conversion)
                ),
            ));
        }
        let mut purchase_percent = None;
        if let Some(r) = &self.purchase {
            let generated = date(&r.generated)?;
            if r.after_micro > r.before_micro
                || r.before_micro.max(r.hourly_micro) > 1_000_000_000_000_000
            {
                return Err(INVALID);
            }
            purchase_percent = percentage(r.before_micro - r.after_micro, r.before_micro);
            rows.push((
                "Compute SP 권고",
                format!("1년 · 선결제 없음 · 30일 분석 · {generated} UTC 생성"),
            ));
            rows.push((
                "추가 구매 검토 비율",
                format!(
                    "{} · 권고 적용 시 예상 온디맨드 비용 감소 비중",
                    pct(purchase_percent)
                ),
            ));
            rows.push((
                "권고 약정액",
                format!(
                    "{}.{:06} USD/시간",
                    r.hourly_micro / 1_000_000,
                    r.hourly_micro % 1_000_000
                ),
            ));
        } else {
            rows.push((
                "추가 구매 검토 비율",
                "산정 불가 · 계정별 Compute SP 권고 내역 없음".into(),
            ));
        }
        Ok(
            json!({"utilization_percent":utilization,"coverage_percent":coverage,
            "uncovered_percent":uncovered,"target_gap_pp":gap,"target_conversion_percent":conversion,
            "purchase_percent":purchase_percent}),
        )
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Ecs {
    launch: String,
    spot_configured: bool,
    running: u32,
    desired: u32,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Cost {
    currency: String,
    estimated: bool,
    daily_micro: [Option<i64>; 14],
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Usage {
    hours: u16,
    p95_bp: u32,
    peak_bp: u32,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Optimizer {
    finding: String,
    refreshed: Option<String>,
    cpu_units: Option<u32>,
    memory_mib: Option<u32>,
    current_cpu_units: Option<u32>,
    current_memory_mib: Option<u32>,
    monthly_savings_cents: Option<u64>,
}

fn date(s: &str) -> Result<NaiveDate, &'static str> {
    let d = NaiveDate::parse_from_str(s, "%Y-%m-%d").map_err(|_| INVALID)?;
    if s.len() != 10 || d.to_string() != s {
        return Err(INVALID);
    }
    Ok(d)
}

fn money(value: i64, currency: &str) -> String {
    let cents = (value.unsigned_abs() + 5000) / 10000;
    let sign = if value < 0 && cents != 0 { "-" } else { "" };
    format!("{sign}{}.{:02} {currency}", cents / 100, cents % 100)
}

impl Optimizer {
    fn explain(&self) -> Result<String, &'static str> {
        let title = match self.finding.as_str() {
            "Optimized" => "적정 규모",
            "Overprovisioned" => "과다 할당 후보",
            "Underprovisioned" => "용량 부족 후보",
            "Stale" | "Unavailable"
                if self.refreshed.is_none()
                    && self.monthly_savings_cents.is_none()
                    && self.cpu_units.is_none()
                    && self.memory_mib.is_none()
                    && self.current_cpu_units.is_none()
                    && self.current_memory_mib.is_none() =>
            {
                return Ok(if self.finding == "Stale" {
                    "태스크 정의 변경 후 권고 갱신 대기"
                } else {
                    "권고 데이터 없음"
                }
                .into());
            }
            _ => return Err(INVALID),
        };
        let refreshed = date(self.refreshed.as_deref().ok_or(INVALID)?)?;
        let mut msg = format!("{title} · {refreshed} UTC 갱신");
        match (
            self.current_cpu_units,
            self.current_memory_mib,
            self.cpu_units,
            self.memory_mib,
        ) {
            (Some(a), Some(b), Some(c), Some(d)) if a.min(b).min(c).min(d) > 0 => {
                msg.push_str(&format!(" · CPU {a} → {c} units, 메모리 {b} → {d} MiB"));
                if let Some(n) = self.monthly_savings_cents {
                    msg.push_str(&format!(
                        " · 할인 반영 월 예상 절감액 {}.{:02} USD",
                        n / 100,
                        n % 100
                    ));
                }
            }
            (None, None, None, None) if self.monthly_savings_cents.is_none() => {}
            _ => return Err(INVALID),
        }
        Ok(msg)
    }
}

fn usage(u: &Option<Usage>) -> Result<String, &'static str> {
    match u {
        Some(v) if (1..=168).contains(&v.hours) && v.p95_bp <= v.peak_bp => Ok(format!(
            "P95 {:.2}% · 최고 {:.2}% · 관측 {}/168시간",
            f64::from(v.p95_bp) / 100.,
            f64::from(v.peak_bp) / 100.,
            v.hours
        )),
        None => Ok("관측값 없음".into()),
        _ => Err(INVALID),
    }
}

pub fn render(input: &str, demo: bool, format: Format) -> Result<String, &'static str> {
    let s: Snapshot = serde_json::from_str(input).map_err(|_| INVALID)?;
    if s.schema != "cce-finops/1" || (s.scope == "usage-only") != s.cost.is_none() {
        return Err(INVALID);
    }
    let end = date(&s.end_exclusive)?;
    let ago = |n| end.checked_sub_days(Days::new(n)).ok_or(INVALID);
    let period = format!("{} – {} UTC", ago(7)?, ago(1)?);
    let prior_period = format!("{} – {} UTC", ago(14)?, ago(8)?);
    let (platform, definition, action) = match (s.platform.as_str(), s.scope.as_str()) {
        ("ecs", "usage-only" | "regional" | "tag") => (
            "Amazon ECS",
            "서비스의 시간별 평균 P95와 관측 최댓값",
            "태스크 CPU·메모리와 Auto Scaling 정책을 대조하세요. Spot은 중단 허용 워크로드부터 검토하세요.",
        ),
        ("cloud-run", "usage-only" | "service") => (
            "Cloud Run",
            "시간마다 리비전별 P95 중 가장 높은 값의 주간 P95와 최댓값",
            "동시 요청 수와 최소 인스턴스 설정을 콜드 스타트 지연과 함께 검토하세요.",
        ),
        ("gke", "usage-only" | "namespace") => (
            "GKE",
            "요청량 대비 컨테이너별 시간 평균 중 가장 높은 값의 주간 P95와 최댓값",
            "Pod requests와 HPA 목표, OOM 및 스케줄링 대기를 함께 검토하세요.",
        ),
        _ => return Err(INVALID),
    };
    let scope = match s.scope.as_str() {
        "tag" => "ECS 비용 할당 태그 합계 · AmortizedCost",
        "regional" => "계정·리전 전체 ECS 합계 · AmortizedCost",
        "service" => "Cloud Run 서비스 · 크레딧 반영",
        "namespace" => "GKE 네임스페이스 할당분 · 크레딧 반영",
        _ if s.savings_plans.is_some() => "ECS 서비스 비용 미조회",
        _ => "사용률 전용 · 비용 조회 안 함",
    };
    let mut rows = vec![("비용 범위", scope.to_owned())];
    let mut previous = None;
    let mut current = None;
    let mut change = None;
    let mut delta = None;
    if let Some(cost) = &s.cost {
        let currency = &cost.currency;
        if (currency == "XXX" && cost.daily_micro.iter().any(Option::is_some))
            || currency.len() != 3
            || !currency.bytes().all(|b| b.is_ascii_uppercase())
            || (s.platform == "ecs" && currency != "USD")
            || cost
                .daily_micro
                .iter()
                .flatten()
                .any(|x| x.unsigned_abs() > i64::MAX as u64 / 14)
        {
            return Err(INVALID);
        }
        previous = cost.daily_micro[..7].iter().copied().sum::<Option<i64>>();
        current = cost.daily_micro[7..].iter().copied().sum::<Option<i64>>();
        let show = |v: Option<i64>| {
            v.map(|n| money(n, currency))
                .unwrap_or_else(|| "확인 불가 · 일별 데이터 누락".into())
        };
        rows.push(("최근 7일", show(current)));
        rows.push(("직전 7일", format!("{} · {prior_period}", show(previous))));
        if let (Some(a), Some(b)) = (previous, current) {
            let diff = b - a;
            delta = Some(diff);
            let mut text = money(diff, currency);
            if a > 0 {
                let pct = diff as f64 * 100. / a as f64;
                change = Some(pct);
                text.push_str(&format!(" ({pct:+.1}%)"));
            }
            rows.push(("전주 대비", text));
        }
        if cost.estimated {
            rows.push(("정산 상태", "잠정 비용 · 청구 갱신 시 변경 가능".into()));
        }
    }
    match (&s.ecs, s.platform.as_str()) {
        (Some(e), "ecs") if matches!(e.launch.as_str(), "FARGATE" | "EC2" | "OTHER") => {
            if e.launch != "FARGATE" && (s.optimizer.is_some() || e.spot_configured) {
                return Err(INVALID);
            }
            let spot = if e.spot_configured {
                " · Spot 전략 설정됨"
            } else {
                ""
            };
            rows.push((
                "현재 서비스",
                format!(
                    "{} · 실행 {} / 목표 {}개{spot}",
                    e.launch, e.running, e.desired
                ),
            ));
            rows.push(("비용 해석","ECS 합계에는 공유 EC2 호스트 요금이 포함되지 않습니다. 서비스 귀속은 태그 범위를 확인하세요.".into()));
        }
        (None, "gke" | "cloud-run") if s.optimizer.is_none() && s.savings_plans.is_none() => {}
        _ => return Err(INVALID),
    }
    rows.push(("리소스 사용률", definition.into()));
    rows.push(("CPU", usage(&s.cpu)?));
    rows.push(("메모리", usage(&s.memory)?));
    if let Some(opt) = &s.optimizer {
        rows.push(("Compute Optimizer", opt.explain()?));
    }
    let plans = s
        .savings_plans
        .as_ref()
        .map(|sp| sp.report(&mut rows))
        .transpose()?;
    let advice = match (&s.cpu, &s.memory) {
        _ if s.ecs.as_ref().is_some_and(|e| e.running < e.desired) => {
            "실행 태스크가 목표 수량에 미달합니다. 배포 이벤트와 대상 상태부터 확인하세요."
        }
        (Some(c), Some(m)) if s.platform == "gke" && c.p95_bp.max(m.p95_bp) > 10000 => {
            "P95 사용률이 요청량을 초과합니다. 컨테이너별 requests, CPU 제한과 메모리 부족 이력을 검토하세요."
        }
        (Some(c), Some(m)) if c.hours == 168 && m.hours == 168 => action,
        _ => "관측 공백이 있습니다. 비가동 시간과 지표 누락을 구분한 뒤 용량을 검토하세요.",
    };
    rows.push(("검토 순서", advice.into()));
    let label = if demo {
        "FinOps · 합성 예시"
    } else {
        "FinOps"
    };
    let title = format!("{platform} · {label}");
    let output = match format {
        Format::Json => {
            let mut result = json!({"report":"cce-finops-report/1","demo":demo,"snapshot":s,
                "previous_micro":previous,"current_micro":current,"delta_micro":delta,"change_percent":change,"review":advice});
            if let Some(stats) = plans {
                result["savings_plans"] = stats;
            }
            result.to_string()
        }
        Format::Text => format!(
            "{title} · {period}\n{}",
            rows.iter()
                .map(|(k, v)| format!("{k}  {v}"))
                .collect::<Vec<_>>()
                .join("\n")
        ),
        Format::Html => {
            let body = rows
                .iter()
                .map(|(k, v)| format!("<dt>{k}</dt><dd>{v}</dd>"))
                .collect::<String>();
            let css = include_str!("report.css");
            format!(
                include_str!("finops.html"),
                css = css,
                title = title,
                period = period,
                body = body
            )
        }
    };
    Ok(output)
}
