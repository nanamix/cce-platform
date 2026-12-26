pub const NVD: &str = "cce_nvd_through_timestamp_seconds";

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Level {
    Block,
    Review,
    Info,
}

use Level::{Block, Info, Review};

impl Level {
    pub fn label(self) -> &'static str {
        match self {
            Block => "즉시 확인",
            Review => "검토",
            Info => "참고",
        }
    }
}

pub struct Metric {
    pub key: &'static str,
    pub label: &'static str,
    pub guide: &'static str,
    level: Level,
}

impl Metric {
    pub fn priority(&self, value: i64, evaluated_at: i64) -> Level {
        let needs_attention = match self.key {
            NVD => value == 0 || evaluated_at - value > 86_400,
            "cce_assets" => value == 0,
            _ => value > 0,
        };
        if needs_attention { self.level } else { Info }
    }
}

const fn metric(
    key: &'static str,
    level: Level,
    label: &'static str,
    guide: &'static str,
) -> Metric {
    Metric {
        key,
        level,
        label,
        guide,
    }
}

pub const SECURITY_HUB: &[Metric] = &[
    metric(
        "cce_securityhub_critical",
        Block,
        "AWS 긴급",
        "Security Hub에서 Critical·Fatal 탐지의 영향과 담당자를 확인하세요.",
    ),
    metric(
        "cce_securityhub_high",
        Review,
        "AWS 높음",
        "High 탐지를 자산별로 검토하세요.",
    ),
    metric(
        "cce_securityhub_unclassified",
        Review,
        "AWS 미분류",
        "Unknown·Other 탐지의 원본 심각도를 확인하세요.",
    ),
    metric(
        "cce_securityhub_open",
        Info,
        "AWS 미해결",
        "New·In Progress 합계입니다. CCE 미완료와 중복될 수 있습니다.",
    ),
];

pub const METRICS: &[Metric] = &[
    metric(
        "cce_findings_sla_overdue",
        Block,
        "SLA 초과",
        "SLA 초과 목록에서 담당자와 재점검 계획을 확인하세요.",
    ),
    metric(
        "cce_findings_critical",
        Block,
        "긴급 미완료",
        "미완료 위험도에서 긴급 항목의 영향 범위를 확인하세요.",
    ),
    metric(
        "cce_alerts_failed",
        Block,
        "긴급 알림 실패",
        "전송 실패 목록에서 채널 상태와 중복 전송 가능성을 확인하세요.",
    ),
    metric(
        "cce_findings_sla_today",
        Review,
        "SLA 오늘 마감",
        "오늘 마감 목록에서 재점검 일시와 증적을 확인하세요.",
    ),
    metric(
        "cce_findings_expired",
        Review,
        "조치 예외 만료",
        "예외 사유를 다시 검토하고 담당자를 지정하세요.",
    ),
    metric(
        "cce_patches_expired",
        Review,
        "패치 예외 만료",
        "승인 대기에 포함됩니다. 만료 건을 먼저 검토하세요.",
    ),
    metric(
        "cce_patches_applied",
        Review,
        "패치 검증 대기",
        "적용 후 서비스 지표와 검증 근거를 대조하세요.",
    ),
    metric(
        "cce_findings_sla_unset",
        Review,
        "SLA 미지정",
        "위험도와 조치 기한을 지정하세요.",
    ),
    metric(
        "cce_findings_overdue",
        Review,
        "조치 예정일 초과",
        "담당자의 목표일 기준입니다. SLA 기한을 별도로 확인하세요.",
    ),
    metric(
        "cce_patches_pending",
        Review,
        "패치 승인 대기",
        "변경 범위와 복구 절차를 검토하세요.",
    ),
    metric(
        "cce_findings_sla_week",
        Review,
        "SLA 7일 이내",
        "내일부터 7일 이내 마감 건의 작업 일정을 잡으세요.",
    ),
    metric(
        "cce_assets",
        Block,
        "등록 자산",
        "자산이 없으면 수집 범위와 부서를 확인하세요.",
    ),
    metric(
        "cce_findings_active",
        Info,
        "미완료 조치",
        "완료와 유효한 예외를 제외한 건수입니다.",
    ),
    metric(
        "cce_cves_critical",
        Info,
        "목록 내 긴급 CVE",
        "로컬 목록 기준입니다. 자산 영향은 패치 후보에서 확인하세요.",
    ),
    metric(
        NVD,
        Block,
        "NVD 동기화 기준",
        "미동기화 또는 판정 시점에 24시간 초과 시 갱신 작업을 확인하세요.",
    ),
];
