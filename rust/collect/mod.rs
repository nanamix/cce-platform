//! Network access is limited to explicit collection commands.
//! 네트워크는 명시적으로 요청한 조회 명령에서만 사용한다.

#[cfg(unix)]
mod agent;
mod cost;
mod ecs;
mod gcp;
mod hub;
mod ops;

use crate::{Format, Snapshot, finops, report};
use aws_config::{BehaviorVersion, Region, SdkConfig, retry::RetryConfig, timeout::TimeoutConfig};
use chrono::{DateTime, Utc};
use clap::{Args, Subcommand, ValueEnum};
use serde_json::{Value, json};
use std::{
    env,
    path::PathBuf,
    time::{Duration, SystemTime},
};

#[derive(Subcommand)]
pub(super) enum Command {
    /// XML 전송 후보 확인, --send 지정 시 제출 / Preview XML files, submit only with --send
    #[cfg(unix)]
    Agent {
        inbox: PathBuf,
        /// 등록된 서버에 XML 제출 / Submit XML to the registered server
        #[arg(long)]
        send: bool,
        /// 반복 주기(분) / Repeat interval in minutes
        #[arg(long, value_parser=clap::value_parser!(u16).range(1..=1440))]
        watch: Option<u16>,
    },
    /// 운영·보안·비용 지표 조회 / Collect operational, security or FinOps metrics
    Collect {
        #[command(subcommand)]
        source: Source,
    },
}

#[derive(Subcommand)]
pub(super) enum Source {
    /// ECS 서비스와 사용률 / ECS service and utilization
    Ecs(Ecs),
    /// Cloud Run 서비스 / Cloud Run service
    CloudRun(Google),
    /// GKE 네임스페이스 / GKE namespace
    Gke(Google),
    /// CCE HTTPS 지표 또는 로컬 파일 / CCE HTTPS metrics or a local snapshot
    Ops {
        /// 지정 계정의 Security Hub 집계 추가 / Include Security Hub aggregates
        #[arg(long)]
        security_hub: bool,
        /// HTTPS 대신 CCE-OPS/1 파일 또는 표준 입력(-) 사용 / Read a CCE-OPS/1 file or stdin (-) instead of HTTPS
        #[arg(long)]
        input: Option<PathBuf>,
        #[command(flatten)]
        output: Output,
    },
    /// AWS Security Hub 미해결 통계 JSON / AWS Security Hub open findings as aggregate JSON
    SecurityHub {
        /// 새 출력 파일 / New output file
        #[arg(short, long)]
        output: Option<PathBuf>,
    },
}

#[derive(Args)]
pub(super) struct Google {
    /// BigQuery 상세 결제 조회, 비용 발생 가능 / Query billable BigQuery billing exports
    #[arg(long)]
    billing: bool,
    #[command(flatten)]
    output: Output,
}

#[derive(Args)]
pub(super) struct Ecs {
    /// Cost Explorer 비용 조회 범위, 기본은 사용률만 / Cost Explorer scope, usage only by default
    #[arg(long, value_enum, default_value = "usage-only")]
    cost_scope: Scope,
    /// Fargate Compute Optimizer 권고 / Request Fargate Compute Optimizer recommendations
    #[arg(long)]
    optimizer: bool,
    /// 계정별 Savings Plans 유료 API 조회 / Query billable account-wide Savings Plans metrics
    #[arg(long)]
    savings_plans: bool,
    /// 목표 충당률(%) / Target coverage (%)
    #[arg(long, requires="savings_plans", value_parser=clap::value_parser!(u8).range(1..=100))]
    target_coverage: Option<u8>,
    #[command(flatten)]
    output: Output,
}

#[derive(Clone, Copy, ValueEnum)]
enum Scope {
    UsageOnly,
    Tag,
    Regional,
}

#[derive(Clone, Copy, ValueEnum)]
enum Render {
    Snapshot,
    Text,
    Html,
    Json,
}

#[derive(Args)]
pub(super) struct Output {
    /// 원본 집계 또는 분석 보고서 / Raw aggregate or rendered report
    #[arg(long, value_enum, default_value = "snapshot")]
    format: Render,
    /// 새 출력 파일 / New output file
    #[arg(long, short)]
    output: Option<PathBuf>,
}

impl Output {
    fn emit(&self, raw: String, operations: bool) -> Result<(), &'static str> {
        if raw.len() as u64 > crate::LIMIT {
            return Err("집계 크기가 입력 한도를 초과했습니다.");
        }
        let format = match self.format {
            Render::Snapshot | Render::Json => Format::Json,
            Render::Text => Format::Text,
            Render::Html => Format::Html,
        };
        // Validate the raw snapshot even when no report is requested.
        // 보고서를 생성하지 않을 때도 원본 집계를 검증한다.
        let rendered = if operations {
            let current = Snapshot::parse(&raw)?;
            let report = report::Report::new(&current, None, false, current.at);
            match format {
                Format::Text => report.text(),
                Format::Html => report.html(),
                Format::Json => report.json().to_string(),
            }
        } else {
            finops::render(&raw, false, format)?
        };
        let body = if matches!(self.format, Render::Snapshot) {
            raw.trim_end()
        } else {
            &rendered
        };
        crate::write_output(self.output.as_deref(), body)
    }
}

// CCE endpoints share a trust policy independent of the cloud providers.
// CCE 엔드포인트는 클라우드 공급자와 별개로 동일한 인증서 정책을 사용한다.
fn cce_client(failure: &'static str) -> Result<reqwest::Client, &'static str> {
    let mut builder = reqwest::Client::builder()
        .https_only(true)
        .redirect(reqwest::redirect::Policy::none())
        .no_proxy()
        .timeout(Duration::from_secs(20));
    if let Some(path) = env::var_os("SSL_CERT_FILE") {
        let roots =
            reqwest::Certificate::from_pem_bundle(&std::fs::read(path).map_err(|_| failure)?)
                .map_err(|_| failure)?;
        if roots.is_empty() {
            return Err(failure);
        }
        builder = builder.tls_certs_merge(roots);
    }
    builder.build().map_err(|_| failure)
}

fn setting(name: &str, pattern: &str) -> Result<String, &'static str> {
    let value = env::var(name).unwrap_or_default();
    let rule = regex::Regex::new(&format!(r"\A(?:{pattern})\z")).map_err(|_| "설정 검증 오류")?;
    if !rule.is_match(&value) {
        return Err(match name {
            "CCE_ECS_CLUSTER" | "CCE_ECS_SERVICE" => {
                "CCE_ECS_CLUSTER와 CCE_ECS_SERVICE를 확인하세요."
            }
            "CCE_ECS_TAG_KEY" | "CCE_ECS_TAG_VALUE" => {
                "CCE_ECS_TAG_KEY와 CCE_ECS_TAG_VALUE가 필요합니다."
            }
            "CCE_GCP_BILLING_TABLE" | "CCE_GCP_BILLING_LOCATION" => {
                "CCE_GCP_BILLING_TABLE과 CCE_GCP_BILLING_LOCATION을 확인하세요."
            }
            n if n.starts_with("CCE_GCP_") => {
                "CCE_GCP_PROJECT, LOCATION 및 서비스 또는 클러스터·네임스페이스 설정을 확인하세요."
            }
            _ => "AWS 대상 계정 ID와 리전 설정을 확인하세요.",
        });
    }
    Ok(value)
}

fn summarize(hours: Vec<(u64, u64)>) -> Value {
    if hours.is_empty() {
        return Value::Null;
    }
    let mut averages: Vec<_> = hours.iter().map(|v| v.0).collect();
    averages.sort_unstable();
    json!({"hours":hours.len(),"p95_bp":averages[(hours.len()*95-1)/100],"peak_bp":hours.iter().map(|v|v.1).max()})
}

#[derive(Debug)]
struct DefaultEndpoints;
impl aws_types::service_config::LoadServiceConfig for DefaultEndpoints {
    fn load_config(&self, _: aws_types::service_config::ServiceConfigKey<'_>) -> Option<String> {
        None
    }
}

async fn aws(prefix: &str) -> Result<(SdkConfig, String, String), &'static str> {
    let account = setting(&format!("{prefix}_ACCOUNT_ID"), "[0-9]{12}")?;
    let region = setting(&format!("{prefix}_REGION"), "[a-z]{2}(-[a-z0-9]+)+-[0-9]+")?;
    let sdk = aws_config::defaults(BehaviorVersion::latest())
        .region(Region::new(region.clone()))
        .retry_config(RetryConfig::standard().with_max_attempts(2))
        .timeout_config(
            TimeoutConfig::builder()
                .connect_timeout(Duration::from_secs(3))
                .operation_timeout(Duration::from_secs(40))
                .build(),
        )
        .load()
        .await;
    // Ignore endpoint overrides from the profile and environment.
    // 프로필과 환경 변수가 지정한 서비스 엔드포인트를 사용하지 않는다.
    let mut builder = sdk.to_builder().service_config(DefaultEndpoints);
    builder.set_endpoint_url(None);
    let config = builder.build();
    let identity = aws_sdk_sts::Client::new(&config)
        .get_caller_identity()
        .send()
        .await
        .map_err(|_| "AWS STS 호출 실패. 자격증명, 리전과 연결을 확인하세요.")?;
    if identity.account() != Some(account.as_str()) {
        return Err("AWS 호출 계정과 대상 계정이 다릅니다.");
    }
    Ok((config, account, region))
}

async fn collect_ecs(opts: Ecs, end: chrono::NaiveDate) -> Result<(), &'static str> {
    let tag = if matches!(opts.cost_scope, Scope::Tag) {
        Some((
            setting("CCE_ECS_TAG_KEY", ".{1,128}")?,
            setting("CCE_ECS_TAG_VALUE", ".{1,256}")?,
        ))
    } else {
        None
    };
    let cluster = setting("CCE_ECS_CLUSTER", r"[A-Za-z0-9_-]{1,255}")?;
    let service = setting("CCE_ECS_SERVICE", r"[A-Za-z0-9_-]{1,255}")?;
    let (config, account, region) = aws("CCE_ECS").await?;
    let mut data = ecs::collect(
        &config,
        &account,
        &region,
        cluster,
        service,
        end,
        opts.optimizer,
    )
    .await?;
    if opts.savings_plans || !matches!(opts.cost_scope, Scope::UsageOnly) {
        let billing = config.to_builder().region(Region::new("us-east-1")).build();
        let ce = aws_sdk_costexplorer::Client::new(&billing);
        if !matches!(opts.cost_scope, Scope::UsageOnly) {
            data["scope"] = json!(if tag.is_some() { "tag" } else { "regional" });
            data["cost"] = cost::costs(
                &ce,
                &account,
                &region,
                end,
                tag.as_ref().map(|(k, v)| (k.as_str(), v.as_str())),
            )
            .await?;
        }
        if opts.savings_plans {
            data["savings_plans"] = cost::plans(&ce, &account, end, opts.target_coverage).await?;
        }
    }
    opts.output.emit(data.to_string(), false)
}

async fn execute(command: Command) -> Result<(), &'static str> {
    let end = DateTime::<Utc>::from(SystemTime::now())
        .date_naive()
        .pred_opt()
        .ok_or("시스템 시간을 확인하세요.")?;
    let source = match command {
        Command::Collect { source } => source,
        #[cfg(unix)]
        Command::Agent { inbox, send, watch } => return agent::run(&inbox, send, watch).await,
    };
    match source {
        Source::Ecs(opts) => collect_ecs(opts, end).await,
        Source::CloudRun(opts) => opts.output.emit(
            gcp::collect("cloud-run", opts.billing, end)
                .await?
                .to_string(),
            false,
        ),
        Source::Gke(opts) => opts.output.emit(
            gcp::collect("gke", opts.billing, end).await?.to_string(),
            false,
        ),
        Source::SecurityHub { output } => {
            let (_, counts) = hub::collect().await?;
            crate::write_output(output.as_deref(), &json!(counts).to_string())
        }
        Source::Ops {
            input,
            security_hub,
            output,
        } => {
            let raw = match input {
                Some(path) => crate::read_data(&path)?,
                None => ops::fetch().await?,
            };
            let raw = if security_hub {
                let base = Snapshot::parse(&raw)?;
                if base.security_hub {
                    return Err("이미 Security Hub 집계가 포함되어 있습니다.");
                }
                let (scope, counts) = hub::collect().await?;
                ops::extend(&base, &scope, counts)
            } else {
                raw
            };
            output.emit(raw, true)
        }
    }
}

pub(super) fn run(command: Command) -> Result<bool, &'static str> {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|_| "네트워크 런타임 초기화 실패")?
        .block_on(execute(command))?;
    Ok(false)
}

#[cfg(test)]
mod tests {
    use super::*;
    use clap::Parser;
    #[test]
    fn explicit_billing() {
        let args = crate::Args::try_parse_from(["cce-ops", "collect", "ecs"]).unwrap();
        assert!(matches!(
            args.command,
            Some(Command::Collect {
                source: Source::Ecs(Ecs {
                    cost_scope: Scope::UsageOnly,
                    savings_plans: false,
                    optimizer: false,
                    ..
                })
            })
        ));
        for args in [
            &["ecs", "--target-coverage", "90"][..],
            &["ecs", "--savings-plans", "--target-coverage", "101"],
            &["gke", "--savings-plans"],
            &["cloud-run", "--optimizer"],
            &["ops", "--billing"],
        ] {
            assert!(
                crate::Args::try_parse_from(
                    ["cce-ops", "collect"]
                        .into_iter()
                        .chain(args.iter().copied())
                )
                .is_err()
            );
        }
    }
    #[test]
    fn observed_hours_only() {
        assert_eq!(summarize(vec![]), Value::Null);
        assert_eq!(
            summarize((1..=100).map(|i| (i, 200)).collect()),
            json!({"hours":100,"p95_bp":95,"peak_bp":200})
        );
    }
}
