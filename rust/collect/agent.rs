//! Forward completed XML files in UTC order. The default scan is strictly local.
//! 작성이 끝난 XML을 UTC 순서로 제출하며 기본 점검은 로컬에서만 수행한다.
use chrono::{DateTime, NaiveDateTime, Utc};
use reqwest::{Client, RequestBuilder, Url};
use serde_json::Value;
use std::{
    env,
    fs::{self, Metadata, OpenOptions},
    io::Read,
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::Path,
    time::{Duration, SystemTime},
};

type Result<T> = std::result::Result<T, &'static str>;
const LIMIT: u64 = 5 * 1024 * 1024;
const STAMP: &str = "%Y%m%dT%H%M%SZ";
const FILE_ERROR: &str = "XML 수신 폴더와 파일의 형식, 링크, 크기, 변경 여부를 확인하세요.";
const CONFIG_ERROR: &str = "CCE_AGENT_SERVER HTTPS 주소와 CCE_AGENT_TOKEN을 확인하세요.";
const API_ERROR: &str = "점검 서버의 인증서, 연결, 제출 키, 일정과 보고서 내용을 확인하세요.";

fn timestamp(raw: &str) -> Result<NaiveDateTime> {
    let parsed = NaiveDateTime::parse_from_str(raw, STAMP).map_err(|_| FILE_ERROR)?;
    if raw.starts_with("0000") || raw.ends_with("60Z") || parsed.format(STAMP).to_string() != raw {
        return Err(FILE_ERROR);
    }
    Ok(parsed)
}

fn same_file(a: &Metadata, b: &Metadata) -> bool {
    a.dev() == b.dev()
        && a.ino() == b.ino()
        && a.len() == b.len()
        && a.nlink() == 1
        && b.nlink() == 1
        && a.mtime() == b.mtime()
        && a.mtime_nsec() == b.mtime_nsec()
        && a.ctime() == b.ctime()
        && a.ctime_nsec() == b.ctime_nsec()
}

fn read_report(path: &Path) -> Result<Vec<u8>> {
    let before = fs::symlink_metadata(path).map_err(|_| FILE_ERROR)?;
    if !before.is_file() || before.nlink() != 1 || !(1..=LIMIT).contains(&before.len()) {
        return Err(FILE_ERROR);
    }
    // Reject symlink swaps and avoid blocking on a replaced FIFO.
    // 심볼릭 링크 교체를 거부하고 FIFO로 교체된 경우 무한 대기를 막는다.
    let mut file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
        .map_err(|_| FILE_ERROR)?;
    if !same_file(&before, &file.metadata().map_err(|_| FILE_ERROR)?) {
        return Err(FILE_ERROR);
    }
    let mut bytes = Vec::with_capacity(before.len() as usize);
    (&mut file)
        .take(LIMIT + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| FILE_ERROR)?;
    if bytes.len() as u64 != before.len()
        || !same_file(&before, &file.metadata().map_err(|_| FILE_ERROR)?)
    {
        return Err(FILE_ERROR);
    }
    Ok(bytes)
}

fn server(base: &str, token: &str) -> Result<Url> {
    let url = Url::parse(base).map_err(|_| CONFIG_ERROR)?;
    let authority = base.strip_prefix("https://").ok_or(CONFIG_ERROR)?;
    if authority.trim_end_matches('/').contains(['/', '@', '\\'])
        || authority.ends_with("//")
        || base.chars().any(|c| c.is_whitespace() || c.is_control())
        || !url.has_host()
        || url.path() != "/"
        || url.query().is_some()
        || url.fragment().is_some()
        || !(43..=128).contains(&token.len())
        || !token
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    {
        return Err(CONFIG_ERROR);
    }
    Ok(url)
}

struct Agent {
    client: Client,
    base: Url,
    token: String,
}

impl Agent {
    fn configured() -> Result<Self> {
        let token = env::var("CCE_AGENT_TOKEN").map_err(|_| CONFIG_ERROR)?;
        let base = server(
            &env::var("CCE_AGENT_SERVER").map_err(|_| CONFIG_ERROR)?,
            &token,
        )?;
        Ok(Self {
            client: super::cce_client(API_ERROR)?,
            base,
            token,
        })
    }

    async fn exchange(&self, req: RequestBuilder) -> Result<Value> {
        let mut response = req
            .bearer_auth(&self.token)
            .send()
            .await
            .map_err(|_| API_ERROR)?;
        if !matches!(response.status().as_u16(), 200 | 201) {
            return Err(API_ERROR);
        }
        let mut body = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|_| API_ERROR)? {
            if body.len() + chunk.len() > 4096 {
                return Err(API_ERROR);
            }
            body.extend_from_slice(&chunk);
        }
        serde_json::from_slice(&body).map_err(|_| API_ERROR)
    }

    async fn schedule(&self) -> Result<Schedule> {
        let url = self
            .base
            .join("/api/v1/agent/schedule")
            .map_err(|_| CONFIG_ERROR)?;
        Schedule::parse(&self.exchange(self.client.get(url)).await?)
    }

    async fn submit(&self, stamp: &str, data: Vec<u8>) -> Result<()> {
        let url = self
            .base
            .join("/api/v1/agent/reports")
            .map_err(|_| CONFIG_ERROR)?;
        let request = self
            .client
            .post(url)
            .header("Content-Type", "application/xml")
            .header("X-Checked-At", stamp)
            .body(data);
        let response = self.exchange(request).await?;
        match response["status"].as_str() {
            Some("accepted" | "duplicate") => Ok(()),
            _ => Err(API_ERROR),
        }
    }
}

struct Schedule {
    start: NaiveDateTime,
    last: Option<NaiveDateTime>,
}

impl Schedule {
    fn parse(data: &Value) -> Result<Self> {
        let stamp = |v: &Value| timestamp(v.as_str().ok_or(API_ERROR)?).map_err(|_| API_ERROR);
        let start = stamp(&data["started"])?;
        let last = match data.get("last_checked").ok_or(API_ERROR)? {
            Value::Null => None,
            value => Some(stamp(value)?),
        };
        Ok(Self { start, last })
    }

    fn skip(&self, checked: NaiveDateTime) -> bool {
        checked < self.start || self.last.is_some_and(|last| checked <= last)
    }
}

async fn scan(inbox: &Path, send: bool) -> Result<usize> {
    if !fs::symlink_metadata(inbox)
        .map_err(|_| FILE_ERROR)?
        .is_dir()
    {
        return Err(FILE_ERROR);
    }
    let agent = send.then(Agent::configured).transpose()?;
    let schedule = if let Some(remote) = &agent {
        Some(remote.schedule().await?)
    } else {
        None
    };
    let now = DateTime::<Utc>::from(SystemTime::now()).naive_utc();
    let pattern = regex::Regex::new(r"^[0-9]{8}T[0-9]{6}Z\.xml$").expect("constant pattern");
    let mut names = Vec::new();
    for entry in fs::read_dir(inbox).map_err(|_| FILE_ERROR)? {
        if let Ok(name) = entry.map_err(|_| FILE_ERROR)?.file_name().into_string()
            && pattern.is_match(&name)
        {
            names.push(name);
        }
    }
    names.sort_unstable();
    let mut count = 0;
    for name in names {
        let stamp = name.trim_end_matches(".xml");
        let checked = timestamp(stamp)?;
        if checked > now || schedule.as_ref().is_some_and(|s| s.skip(checked)) {
            continue;
        }
        let data = read_report(&inbox.join(&name))?;
        if let Some(remote) = &agent {
            remote.submit(stamp, data).await?;
        }
        count += 1;
    }
    Ok(count)
}

pub(super) async fn run(inbox: &Path, send: bool, watch: Option<u16>) -> Result<()> {
    if watch.is_some_and(|n| !(1..=1440).contains(&n)) {
        return Err("반복 주기는 1~1440분입니다.");
    }
    loop {
        match scan(inbox, send).await {
            Ok(n) => println!("{} {n}", if send { "제출" } else { "로컬 후보" }),
            Err(err) if watch.is_some() => eprintln!("cce-ops: {err} 다음 주기에 다시 시도합니다."),
            Err(err) => return Err(err),
        }
        let Some(minutes) = watch else { return Ok(()) };
        tokio::time::sleep(Duration::from_secs(u64::from(minutes) * 60)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::{os::unix::fs::symlink, time::UNIX_EPOCH};

    #[test]
    fn https_origin_and_token_only() {
        let token = "a".repeat(43);
        for base in [
            "http://localhost",
            "https://alice@example.invalid",
            "https://@example.invalid",
            "https://example.invalid/other/..",
            "https://example.invalid?query",
            "https://example.invalid/#fragment",
            "https://example.invalid:70000",
        ] {
            assert!(server(base, &token).is_err());
        }
        let base = "https://example.invalid:8443/";
        assert_eq!(server(base, &token).unwrap().as_str(), base);
        assert!(server(base, "short").is_err());
        assert!(server(base, &format!("{token} ")).is_err());
    }

    #[test]
    fn schedule_is_inclusive_only_at_start() {
        let mut data = json!({"started":"20260201T080000Z","last_checked":null});
        let window = Schedule::parse(&data).unwrap();
        let stamp = timestamp("20260201T080000Z").unwrap();
        assert!(!window.skip(stamp));
        assert!(window.skip(timestamp("20260201T075959Z").unwrap()));
        data["last_checked"] = json!("20260201T080000Z");
        let window = Schedule::parse(&data).unwrap();
        assert!(window.skip(stamp));
        assert!(!window.skip(timestamp("20260201T080001Z").unwrap()));
        assert!(Schedule::parse(&json!({})).is_err());
        assert!(timestamp("20260230T120000Z").is_err());
        assert!(timestamp("20260101T235960Z").is_err());
    }

    #[test]
    fn local_preview_skips_unfinished_files_and_refuses_links() {
        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = env::temp_dir().join(format!("cce-agent-{}-{unique}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let xml = dir.join("20240101T000000Z.xml");
        fs::write(&xml, b"<report/>").unwrap();
        fs::write(dir.join("manual.xml"), b"").unwrap();
        fs::write(dir.join("29990101T000000Z.xml"), b"").unwrap();
        let runtime = tokio::runtime::Builder::new_current_thread()
            .build()
            .unwrap();
        assert_eq!(runtime.block_on(scan(&dir, false)), Ok(1));
        assert!(runtime.block_on(run(&dir, false, Some(0))).is_err());
        assert!(runtime.block_on(run(&dir, false, Some(1441))).is_err());
        let alias = dir.join("20240102T000000Z.xml");
        symlink(&xml, &alias).unwrap();
        assert!(runtime.block_on(scan(&dir, false)).is_err());
        fs::remove_file(&alias).unwrap();
        fs::hard_link(&xml, &alias).unwrap();
        assert!(read_report(&xml).is_err());
        fs::remove_file(&alias).unwrap();
        let file = fs::File::create(&xml).unwrap();
        assert!(read_report(&xml).is_err());
        file.set_len(LIMIT + 1).unwrap();
        assert!(read_report(&xml).is_err());
        fs::remove_dir_all(&dir).unwrap();
    }
}
