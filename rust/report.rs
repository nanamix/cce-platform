use crate::metrics::{Level, METRICS, Metric, NVD, SECURITY_HUB};
use crate::snapshot::{Snapshot, kst};
use serde_json::{Value, json};
use std::fmt::Write;

struct Row {
    metric: &'static Metric,
    level: Level,
    value: i64,
    delta: Option<i64>,
}

impl Row {
    fn display(&self) -> String {
        match self.metric.key {
            NVD => kst(self.value),
            "cce_assets" => format!("{}대", self.value),
            _ => format!("{}건", self.value),
        }
    }

    fn change(&self) -> String {
        match self.delta {
            None => "—".into(),
            Some(0) => "0".into(),
            Some(n) => format!("{n:+}"),
        }
    }
}

pub struct Report<'a> {
    current: &'a Snapshot,
    baseline: Option<&'a Snapshot>,
    demo: bool,
    evaluated_at: i64,
    rows: Vec<Row>,
}

impl<'a> Report<'a> {
    pub fn new(
        current: &'a Snapshot,
        baseline: Option<&'a Snapshot>,
        demo: bool,
        evaluated_at: i64,
    ) -> Self {
        let mut rows: Vec<_> = METRICS
            .iter()
            .chain(if current.security_hub {
                SECURITY_HUB
            } else {
                &[]
            })
            .map(|metric| {
                let value = current.values[metric.key];
                Row {
                    metric,
                    level: metric.priority(value, evaluated_at),
                    value,
                    delta: baseline
                        .filter(|_| metric.key != NVD)
                        .map(|old| value - old.values[metric.key]),
                }
            })
            .collect();
        rows.sort_by_key(|r| r.level);
        Self {
            current,
            baseline,
            demo,
            evaluated_at,
            rows,
        }
    }

    pub fn blocked(&self) -> bool {
        self.rows.iter().any(|r| r.level == Level::Block)
    }

    fn period(&self) -> String {
        let mut period = format!("{} KST", kst(self.current.at));
        if let Some(old) = self.baseline {
            write!(period, " · 비교 기준 {} KST", kst(old.at)).unwrap();
        }
        if self.evaluated_at != self.current.at {
            write!(period, " · 판정 {} KST", kst(self.evaluated_at)).unwrap();
        }
        if self.demo {
            period.insert_str(0, "합성 예시 · ");
        }
        period.push_str(if self.current.security_hub {
            " · Security Hub 포함"
        } else {
            " · Security Hub 미수집"
        });
        period
    }

    pub fn text(&self) -> String {
        let mut out = format!("CCE 운영 점검  |  {}\n", self.period());
        for row in &self.rows {
            write!(
                out,
                "\n[{}] {}  {}",
                row.level.label(),
                row.metric.label,
                row.display()
            )
            .unwrap();
            if row.delta.is_some() {
                write!(out, " ({})", row.change()).unwrap();
            }
            if row.level != Level::Info {
                write!(out, "  {}", row.metric.guide).unwrap();
            }
        }
        out.push_str("\n\n지표 간 중복이 있습니다. 증감은 두 시점의 순변화입니다.");
        out
    }

    pub fn json(&self) -> Value {
        json!({
            "version": 1,
            "security_hub": self.current.security_hub,
            "demo": self.demo,
            "evaluated_at": self.evaluated_at,
            "captured_at": self.current.at,
            "baseline_at": self.baseline.map(|s| s.at),
            "metrics": self.current.values,
            "delta": self.rows.iter().filter_map(|r| r.delta.map(|n| (r.metric.key, n))).collect::<std::collections::BTreeMap<_,_>>(),
            "block": self.keys(Level::Block),
            "review": self.keys(Level::Review),
        })
    }

    fn keys(&self, level: Level) -> Vec<&'static str> {
        self.rows
            .iter()
            .filter(|r| r.level == level)
            .map(|r| r.metric.key)
            .collect()
    }

    pub fn html(&self) -> String {
        // Only constants and validated integers/dates reach the markup. / 상수와 검증된 정수 및 날짜만 마크업에 삽입한다.
        let mut body = String::new();
        for row in &self.rows {
            let class = match row.level {
                Level::Block => "block",
                Level::Review => "review",
                Level::Info => "info",
            };
            write!(body, r#"<tr class="{class}"><td><span>{}</span></td><th scope="row">{}</th><td>{}</td><td>{}</td><td>{}</td></tr>"#,
                row.level.label(), row.metric.label, row.display(), row.change(), row.metric.guide).unwrap();
        }
        let data = &self.current.values;
        let active = data["cce_findings_active"];
        let mut remaining = active;
        let mut bars = String::new();
        for (label, key) in [
            ("초과", "overdue"),
            ("오늘", "today"),
            ("1~7일", "week"),
            ("미지정", "unset"),
            ("8일 이상", "later"),
        ] {
            let count = if key == "later" {
                remaining
            } else {
                data[&format!("cce_findings_sla_{key}")[..]]
            };
            remaining -= count;
            write!(bars, r#"<div class="{key}"><b>{label}</b><progress aria-label="{label}" max="{}" value="{count}"></progress><strong>{count}</strong></div>"#, active.max(1)).unwrap();
        }
        format!(
            include_str!("report.html"),
            css = include_str!("report.css"),
            period = self.period(),
            blocked = self.keys(Level::Block).len(),
            review = self.keys(Level::Review).len(),
            active = active,
            assets = data["cce_assets"],
            bars = bars,
            body = body
        )
    }
}
