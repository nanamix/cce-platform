# CCE Ops v0.2.1 설치

Go, Rust, Cargo, Python을 설치하지 않아도 됩니다. 점검 대시보드만 필요하다면 [Desktop 설치 안내](https://github.com/nanamix/cce-platform/blob/main/docs/DESKTOP.md)를 이용하세요.

[GitHub Release](https://github.com/nanamix/cce-platform/releases/tag/v0.2.1)에서 `SHA256SUMS`와 아래 파일 한 개를 같은 폴더에 받습니다. `uname -sm`으로 운영체제와 CPU를 확인하세요.

| 환경 | 파일 |
|---|---|
| macOS Apple Silicon | `cce-ops-v0.2.1-macos-arm64.zip` |
| macOS Intel | `cce-ops-v0.2.1-macos-x86_64.zip` |
| Linux ARM64 (aarch64) | `cce-ops-v0.2.1-linux-arm64.tar.gz` |
| Linux x86_64 | `cce-ops-v0.2.1-linux-x86_64.tar.gz` |
| Windows x64 | `cce-ops-v0.2.1-windows-x86_64.zip` |

## macOS와 Linux에서 무결성 확인과 실행

아래 예시는 Apple Silicon용입니다. 선택한 파일명으로 `archive`를 바꿉니다. 검증 결과가 `OK`일 때만 빈 폴더에 압축을 풀어 사용합니다. Linux에서는 `shasum -a 256` 대신 `sha256sum`도 사용할 수 있습니다.

```sh
archive=cce-ops-v0.2.1-macos-arm64.zip
grep -F "  $archive" SHA256SUMS | shasum -a 256 -c -
```

```sh
case "$archive" in
  *.zip) ditto -x -k "$archive" . && cd "${archive%.zip}" ;;
  *.tar.gz) tar -xzf "$archive" && cd "${archive%.tar.gz}" ;;
esac
./cce-ops --version
./cce-ops --demo
./cce-ops --finops --demo
./cce-ops collect --help
```

CLI와 두 HTML 예시는 Python, 서버, 클라우드 계정 없이 실행됩니다. Linux 빌드 환경은 Ubuntu 24.04입니다. macOS 패키지는 Rust 실행 파일을 호출하는 Finder용 `CCE Ops.app`도 포함합니다. 앱은 임시 서명(ad hoc) 상태이며 Developer ID 서명과 Apple 공증을 받지 않았습니다. 실행이 차단되면 조직의 배포 관리자에게 문의하세요.

## Windows x64에서 실행

Windows용 ZIP과 같은 이름의 `.sha256` 파일을 제공받은 경우 PowerShell에서 `Get-FileHash -Algorithm SHA256` 결과를 대조한 뒤 압축을 풀고 해당 폴더에서 `.\cce-ops.exe --demo`를 실행하세요. 브라우저로 `demo.ops.html`과 `finops.ops.html`을 열어 예시를 볼 수도 있습니다. 자동 XML 전송용 `agent`는 Unix 전용입니다.

## 실제 환경 연결

- [FinOps](https://github.com/nanamix/cce-platform/blob/v0.2.1/FINOPS.md)에서 AWS 계정·리전과 ECS 서비스 또는 GCP 프로젝트와 리소스를 지정합니다. `./cce-ops collect ecs --format text`, `collect cloud-run`, `collect gke`가 사용률을 조회합니다. 비용 조회는 ECS의 `--cost-scope tag|regional`, `--savings-plans` 또는 GCP의 `--billing`으로 선택합니다. API 호출과 쿼리 비용을 먼저 확인하세요.
- [운영 지표](https://github.com/nanamix/cce-platform/blob/v0.2.1/CCE-OPS.md)는 `./cce-ops collect ops --input current.prom --format html -o current.ops.html`로 분석합니다. `--input`을 생략하면 HTTPS 서버를 조회합니다. `--security-hub`는 해당 계정과 리전의 탐지 통계를 추가합니다.
- [XML 전송](https://github.com/nanamix/cce-platform/blob/v0.2.1/OPERATIONS.md)은 `./cce-ops agent /var/lib/cce-inbox`로 먼저 후보를 확인합니다. `--send`를 지정해야 전송합니다.

자격증명은 승인된 실행 역할, ADC 또는 `op run --env-file`로 전달합니다. 보고서는 접근이 제한된 폴더에 보관합니다. 이전 버전으로 되돌리려면 새 프로세스를 종료하고 이전 설치 경로를 다시 선택합니다. 기존 Flask 명령이 Rust를 호출하는 경우에는 `CCE_OPS_BIN`에 호환되는 실행 파일의 절대 경로를 지정하세요.
