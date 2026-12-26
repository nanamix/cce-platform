#![forbid(unsafe_code)]

mod collect;
mod finops;
mod metrics;
mod report;
mod snapshot;

use clap::{Parser, ValueEnum};
use snapshot::Snapshot;
use std::{
    fs::{File, OpenOptions},
    io::{self, Read, Write},
    path::{Path, PathBuf},
    process::ExitCode,
    time::{SystemTime, UNIX_EPOCH},
};

#[derive(Clone, Copy, ValueEnum)]
enum Format {
    Text,
    Html,
    Json,
}

#[derive(Parser)]
#[command(
    version,
    about,
    subcommand_negates_reqs = true,
    args_conflicts_with_subcommands = true,
    after_help = "종료 코드  0 정상 출력 · 1 점검 기준 위반 · 2 입력 또는 실행 오류"
)]
struct Args {
    #[command(subcommand)]
    command: Option<collect::Command>,
    /// CCE 지표(.prom) 또는 FinOps 입력(.finops.json). 표준 입력은 - 사용 / Read CCE metrics (.prom) or FinOps data (.finops.json). Use - for stdin
    #[arg(required_unless_present = "demo")]
    input: Option<PathBuf>,
    /// 같은 환경에서 먼저 수집한 비교 파일 / Compare with an earlier snapshot from the same environment
    #[arg(long)]
    baseline: Option<PathBuf>,
    /// 내장 합성 데이터로 운영 지표 비교 또는 FinOps 분석 실행 / Analyze the built-in synthetic operations or FinOps sample
    #[arg(long, conflicts_with_all = ["input", "baseline", "check"])]
    demo: bool,
    /// AWS ECS, Cloud Run 또는 GKE 비용과 사용률 분석 / Analyze AWS ECS, Cloud Run or GKE costs and utilization
    #[arg(long, conflicts_with_all = ["baseline","check","require_security_hub"])]
    finops: bool,
    /// 출력 형식 / Output format
    #[arg(long, value_enum, default_value = "text")]
    format: Format,
    /// 새 파일에 저장합니다. 기존 파일은 덮어쓰지 않습니다 / Write to a new file without overwriting existing data
    #[arg(long, short)]
    output: Option<PathBuf>,
    /// 한국 시간 오늘의 집계만 허용하고 즉시 확인할 지표가 있으면 1 반환 / Require today's KST snapshot and exit with 1 for urgent items
    #[arg(long)]
    check: bool,
    /// AWS Security Hub 집계가 없는 입력을 거부합니다 / Reject input without AWS Security Hub metrics
    #[arg(long)]
    require_security_hub: bool,
}

const LIMIT: u64 = 64 * 1024;

fn read_data(path: &Path) -> Result<String, &'static str> {
    let reader: Box<dyn Read> = if path == Path::new("-") {
        Box::new(io::stdin())
    } else {
        Box::new(File::open(path).map_err(|_| "입력 파일의 경로와 읽기 권한을 확인하세요.")?)
    };
    let mut data = String::new();
    reader
        .take(LIMIT + 1)
        .read_to_string(&mut data)
        .map_err(|_| "UTF-8 입력을 읽을 수 없습니다.")?;
    if data.len() as u64 > LIMIT {
        return Err("지표 파일이 64 KiB를 초과합니다.");
    }
    Ok(data)
}

fn read(path: &Path) -> Result<Snapshot, &'static str> {
    Snapshot::parse(&read_data(path)?)
}

fn save(path: &Path, output: &str) -> Result<(), &'static str> {
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let mut file = options
        .open(path)
        .map_err(|_| "새 출력 파일을 만들 수 없습니다. 이름 중복과 권한을 확인하세요.")?;
    writeln!(file, "{output}").map_err(
        |_| "보고서 저장이 중단되었습니다. 파일 시스템의 여유 공간과 쓰기 권한을 확인하세요.",
    )
}

fn operations(args: &Args) -> Result<(String, bool), &'static str> {
    let (current, baseline) = if args.demo {
        (
            Snapshot::parse(include_str!("demo/current.txt"))?,
            Some(Snapshot::parse(include_str!("demo/baseline.txt"))?),
        )
    } else {
        let path = args.input.as_deref().ok_or("입력 파일이 필요합니다.")?;
        if path == Path::new("-") && args.baseline.as_deref() == Some(path) {
            return Err("표준 입력은 한 번만 사용할 수 있습니다.");
        }
        (read(path)?, args.baseline.as_deref().map(read).transpose()?)
    };
    if args.require_security_hub && !current.security_hub {
        return Err(
            "Security Hub 지표가 필요합니다. ops-snapshot --security-hub로 다시 수집하세요.",
        );
    }
    if let Some(old) = &baseline {
        current.check_baseline(old)?;
    }
    let evaluated_at = if args.check {
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|_| "시스템 시각을 확인하세요.")?;
        let now = now.as_secs() as i64;
        current.check_age(now)?;
        now
    } else {
        current.at
    };
    let report = report::Report::new(&current, baseline.as_ref(), args.demo, evaluated_at);
    let output = match args.format {
        Format::Text => report.text(),
        Format::Html => report.html(),
        Format::Json => report.json().to_string(),
    };
    Ok((output, args.check && report.blocked()))
}

fn run(args: Args) -> Result<bool, &'static str> {
    if let Some(command) = args.command {
        return collect::run(command);
    }
    let (output, blocked) = if args.finops {
        let data = if args.demo {
            include_str!("demo/ecs.json").to_owned()
        } else {
            read_data(args.input.as_deref().ok_or("입력 파일이 필요합니다.")?)?
        };
        (finops::render(&data, args.demo, args.format)?, false)
    } else {
        operations(&args)?
    };
    write_output(args.output.as_deref(), &output)?;
    Ok(blocked)
}

fn write_output(path: Option<&Path>, output: &str) -> Result<(), &'static str> {
    if let Some(path) = path {
        save(path, output)?;
    } else {
        writeln!(io::stdout().lock(), "{output}").map_err(|_| "결과를 기록할 수 없습니다.")?;
    }
    Ok(())
}

fn main() -> ExitCode {
    match run(Args::parse()) {
        Ok(false) => ExitCode::SUCCESS,
        Ok(true) => ExitCode::FAILURE,
        Err(message) => {
            eprintln!("cce-ops: {message}");
            ExitCode::from(2)
        }
    }
}

#[cfg(test)]
mod tests;
