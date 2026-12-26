//! Authenticate only to the requested HTTPS metrics endpoint.
//! 지정한 HTTPS 지표 경로에만 인증 정보를 보낸다.
use super::hub::Counts;
use crate::Snapshot;
use reqwest::{StatusCode, Url};
use sha2::{Digest, Sha256};
use std::{env, fmt::Write};

const CONFIG: &str = "CCE_METRICS_URL(https://호스트/metrics)과 CCE_METRICS_TOKEN을 확인하세요.";
const FAILED: &str = "CCE 지표를 조회하지 못했습니다. HTTPS 인증서, 연결과 권한을 확인하세요.";

fn endpoint(raw: &str) -> Result<Url, &'static str> {
    let url = Url::parse(raw).map_err(|_| CONFIG)?;
    if url.scheme() != "https"
        || url.host_str().is_none()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
        || url.path() != "/metrics"
    {
        return Err(CONFIG);
    }
    Ok(url)
}

pub(super) async fn fetch() -> Result<String, &'static str> {
    let url = endpoint(&env::var("CCE_METRICS_URL").map_err(|_| CONFIG)?)?;
    let token = env::var("CCE_METRICS_TOKEN").map_err(|_| CONFIG)?;
    if token.len() < 32 || !token.bytes().all(|c| c.is_ascii_graphic()) {
        return Err(CONFIG);
    }
    let mut response = super::cce_client(FAILED)?
        .get(url)
        .bearer_auth(token)
        .send()
        .await
        .map_err(|_| FAILED)?;
    if response.status() != StatusCode::OK {
        return Err(FAILED);
    }
    let mut data = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(|_| FAILED)? {
        if data.len() + chunk.len() > crate::LIMIT as usize {
            return Err(FAILED);
        }
        data.extend_from_slice(&chunk)
    }
    String::from_utf8(data).map_err(|_| FAILED)
}

pub(super) fn extend(base: &Snapshot, aws_scope: &str, counts: Counts) -> String {
    // Preserve the CCE capture time. Bind comparisons to both scopes.
    // CCE 집계 시각을 유지하고 두 범위가 모두 같을 때만 비교한다.
    let scope = Sha256::digest(format!("{}:securityhub:{aws_scope}", base.scope));
    let mut out = format!("# CCE-OPS/2 {} {}\n", base.at, &format!("{scope:x}")[..32]);
    for (key, value) in base.values.iter().chain(counts.iter()) {
        writeln!(out, "{key} {value}").unwrap();
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_secure_metrics_urls() {
        for raw in [
            "http://example.org/metrics",
            "https://user@example.org/metrics",
            "https://example.org/metrics?t=1",
            "https://example.org/",
        ] {
            assert!(endpoint(raw).is_err());
        }
        assert!(endpoint("https://example.org:8443/metrics").is_ok());
    }
    #[test]
    fn bind_aws_and_cce_scope() {
        let mut base = Snapshot::parse(include_str!("../demo/current.txt")).unwrap();
        let mut counts = Counts::new();
        base.values.retain(|key, value| {
            if key.starts_with("cce_securityhub_") {
                counts.insert(*key, *value);
                false
            } else {
                true
            }
        });
        let first = extend(&base, "123456789012:us-east-1", counts.clone());
        assert!(!first.contains("123456789012"));
        let a = Snapshot::parse(&first).unwrap();
        let b = Snapshot::parse(&extend(&base, "123456789012:us-west-2", counts)).unwrap();
        assert!(a.security_hub);
        assert_ne!(a.scope, b.scope);
        assert_eq!(a.at, base.at);
    }
}
