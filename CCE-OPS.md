# CCE Ops 운영 가이드

CCE Ops는 보안 운영 지표와 [AWS·GCP FinOps](FINOPS.md) 데이터를 직접 조회하거나 집계 파일을 분석합니다. Rust 실행 파일은 터미널·HTML·JSON 출력을 지원합니다. [XML 에이전트](OPERATIONS.md)는 `--send`를 지정할 때만 보고서를 전송합니다. DB 접근과 조치 승인은 Flask 웹 서비스가 담당합니다.

[macOS·Linux 다운로드와 설치](docs/INSTALL.md)에서 CPU에 맞는 패키지를 선택하세요. 패키지를 사용하면 소스 빌드를 건너뛸 수 있습니다.

## Mac에서 시작하기

직접 빌드하려면 최신 안정 Rust와 macOS 기본 도구를 사용합니다. 처음 빌드할 때는 의존성 다운로드가 필요합니다.

```sh
sh scripts/build_macos_app.sh
```

1. 마지막 줄에 표시된 `target/.build.noindex/macos.XXXXXX/CCE Ops.app`을 Finder의 **이동 → 폴더로 이동**에서 엽니다. 옆의 `demo.ops.html`은 합성 데이터로 만든 예시입니다. 앱은 로컬 임시 서명만 하며 공증·설치는 수행하지 않습니다. `cargo clean` 전에 계속 사용할 앱은 빌드 폴더 밖으로 복사하세요.
2. **운영 지표 예시**로 보고서 구성을 확인하거나 **운영 지표 분석**에서 관리자 대시보드의 **운영 지표 다운로드 (.prom)** 파일을 선택합니다. **두 시점 비교**에서는 현재 파일을 먼저, 이전 파일을 두 번째로 선택합니다.
3. **FinOps 분석**에서는 Collector의 `.finops.json` 파일을 선택합니다. **FinOps 예시**는 AWS 접속 없이 Fargate 비용 분석을 시연합니다.
4. **운영 서버 직접 분석** 또는 **ECS 직접 분석**, **Cloud Run 직접 분석**, **GKE 직접 분석**을 선택하면 승인된 환경 설정으로 조회합니다. Finder에서는 1Password CLI 환경 파일을 선택할 수 있습니다.
5. 승인된 경로에 새 이름으로 저장하면 기본 브라우저가 HTML을 엽니다. 보안 운영 보고서에서 참고 지표를 숨겨도 인쇄할 때는 전체 표를 표시합니다. HTML은 외부 리소스와 스크립트를 사용하지 않습니다.

## 터미널과 자동화

```sh
cargo build --release --locked
target/release/cce-ops --demo
target/release/cce-ops --demo --format html -o demo.ops.html
target/release/cce-ops today.prom --baseline yesterday.prom --format json -o change.ops.json
```

### HTTPS로 운영 지표 조회

`CCE_METRICS_URL`에 `https://호스트/metrics`를 지정하고 [지표 전용 토큰](OPERATORS.md) `CCE_METRICS_TOKEN`을 1Password 참조로 주입합니다. 사설 CA를 사용하면 `SSL_CERT_FILE`에 PEM 파일 경로를 지정합니다. CCE 연결은 리디렉션과 프록시를 사용하지 않습니다.

```sh
op run --env-file "$HOME/.config/cce-platform/metrics.env" -- target/release/cce-ops collect ops -o today.prom
target/release/cce-ops collect ops --input today.prom --format html -o today.ops.html
```

### 서버 CLI 연동

서버에서 직접 실행할 때는 초기화한 환경의 가상환경을 활성화합니다. 부서별 설치에서는 [운영 가이드](OPERATORS.md)에 따라 해당 부서의 환경 파일과 `CCE_TENANT_ID`를 선택하세요. 아래 예시는 Bash 또는 zsh에서 표준 입력으로 연결합니다. 파이프 왼쪽 프로세스에만 서버 자격증명을 주입합니다.

```sh
set -o pipefail
op run --env-file "$HOME/.config/cce-platform/production.env" -- \
  python -m flask --app app:create_app ops-snapshot | \
  target/release/cce-ops --check --format json -o daily.ops.json -
```

| 종료 코드 | 의미와 후속 조치 |
|---|---|
| 0 | 출력 성공. `--check`를 지정했다면 즉시 확인할 지표가 없습니다. |
| 1 | `--check`에서 즉시 확인할 지표가 있습니다. 결과의 `block`을 확인하세요. |
| 2 | 입력·실행 오류입니다. 파일, 권한, 수집 시각과 스키마 버전을 확인하고 다시 수집하세요. |

자동화에서는 0일 때만 다음 단계로 진행하세요. `--check`는 한국 시간 오늘 0시부터 실행 시각까지 수집한 파일만 받습니다. 자정이 지나면 오늘 마감 건이 초과로 바뀌므로 다시 수집하세요. 변경 직전에는 최신 상태를 반영한 집계 파일을 생성하세요. 과거 보고서와 합성 예시는 `--check` 없이 분석하세요.

## AWS Security Hub 연동

CCE의 운영 지표 15개에 미해결 탐지 집계 4개를 추가하려면 `cce-ops collect ops --security-hub`를 실행합니다. `--input today.prom`을 추가하면 CCE 서버에 접속하지 않고 로컬 기본 지표를 사용합니다. `cce-ops collect security-hub`는 탐지 통계만 JSON으로 출력합니다. 확장된 지표를 비교할 때는 동일한 조회 경로와 계정·리전을 사용합니다.

### 조회 범위와 사전 조건

1. 승인된 실행 환경에 `cce-ops`를 설치합니다. 기존 Flask CLI의 `ops-snapshot --security-hub`도 Rust Collector를 호출하므로 `PATH`에 추가하거나 `CCE_OPS_BIN`에 절대 경로를 지정합니다.
2. [AWS STS GetCallerIdentity](https://docs.aws.amazon.com/STS/latest/APIReference/API_GetCallerIdentity.html)로 확인할 역할을 선택합니다. 실행 역할 또는 승인된 AWS 프로필을 사용합니다. [GetFindingStatisticsV2](https://docs.aws.amazon.com/securityhub/1.0/APIReference/API_GetFindingStatisticsV2.html)의 IAM 작업은 `securityhub:GetAdhocInsightResults`입니다. 앱이 권한이나 서비스 구성을 변경하지 않습니다.
3. 실행 환경에 `CCE_SECURITY_HUB_ACCOUNT_ID`(12자리)와 `CCE_SECURITY_HUB_REGION`(예: `ap-northeast-2`)을 설정합니다. 부서별 설치는 `CCE_TENANT_ID`를 지정하고 해당 부서 접두사를 사용합니다. 예를 들어 `acme.ops`의 리전 변수는 `CCE_T_ACME_OPS_SECURITY_HUB_REGION`입니다. 공용 설정으로 대체하지 않습니다.
4. 계정별로 실행 환경과 자격증명을 분리하세요. STS 호출 계정이 지정한 계정과 같아야 하며, 통계 조건에도 계정과 리전을 지정합니다. 위임 관리자 계정에서도 조직 전체나 다른 회원 계정을 집계하지 않습니다. 필터는 애플리케이션이 선택한 범위이며 IAM 권한 경계를 대신하지 않습니다.

### 실행과 검증

처음에는 합성 예시로 출력을 확인하세요. 실제 조회는 승인된 환경에서만 실행합니다. 아래 자동화는 표준 입력으로 전달해 중간 파일을 남기지 않습니다.

```sh
export CCE_OPS_BIN="$PWD/target/release/cce-ops"
target/release/cce-ops --demo --require-security-hub

set -o pipefail
op run --env-file "$HOME/.config/cce-platform/production.env" -- \
  python -m flask --app app:create_app ops-snapshot --security-hub | \
  target/release/cce-ops --check --require-security-hub --format json -o aws.ops.json -
```

최초 검증 시 Security Hub 콘솔에서 같은 계정·리전과 [OCSF 탐지 상태](https://github.com/ocsf/ocsf-schema/blob/main/events/findings/finding.json) New(1), In Progress(2)를 선택해 심각도별 건수를 대조합니다. 조회 결과에는 탐지 원문이나 리소스 목록을 요청하지 않습니다. SDK가 거부 응답을 받거나 집계가 누락되면 CLI가 실패합니다. 명시적으로 빈 심각도 목록을 받은 경우만 모든 건수를 0으로 처리합니다. 0건으로 수집 범위의 완전성을 판단할 수는 없습니다.

| 추가 지표 | 범위 | 1건 이상일 때 |
|---|---|---|
| `cce_securityhub_critical` | Critical + Fatal | 즉시 확인, `--check` 종료 코드 1 |
| `cce_securityhub_high` | High | 검토 |
| `cce_securityhub_unclassified` | Unknown + Other | 원본 심각도 검토 |
| `cce_securityhub_open` | 두 상태의 모든 심각도 | 참고 |

AWS 미해결 건수에는 위 세 부분집합이 포함됩니다. CCE 미완료와 동일한 문제일 수 있으므로 합산하지 않습니다. AWS 연동이 필수인 자동화에는 `--require-security-hub`를 사용하세요. 기본 파일만 들어오면 종료 코드 2를 반환합니다. 수집 프로세스의 실패도 확인하고, 실패 시 이전 결과를 재사용하지 마세요.

확장 파일은 `# CCE-OPS/2`와 19개 게이지를 사용합니다. 비교용 지문에 계정과 리전을 반영하고 원문 값은 저장하지 않습니다. 같은 부서·키·계정·리전의 확장 파일끼리만 비교하세요. 기본 파일과 교차 비교할 수 없습니다. JSON의 `security_hub`는 포함 여부를 나타내며 JSON 출력 형식은 버전 1을 유지합니다. 기존 앱으로 되돌릴 때는 수집과 판정 양쪽에서 AWS 옵션을 제거하고 기본 파일을 새로 생성합니다.

## 판정 기준과 확인 순서

| 분류 | 조건 | CCE에서 확인할 곳 |
|---|---|---|
| 즉시 확인 | SLA 초과, 긴급 미완료, 긴급 알림 전송 실패 중 하나라도 1건 이상 | 미완료 조치 SLA, 미완료 위험도, 긴급 알림 전송 실패 |
| 즉시 확인 | 등록 자산 0대, NVD 미동기화 또는 마지막 동기화 구간이 끝난 뒤 24시간 초과 | 자산 관리, [CVE 갱신 작업](CVE.md) |
| 검토 | SLA 오늘 마감·내일부터 7일 이내·미지정, 조치 예정일 초과, 조치 또는 패치 예외 만료, 패치 승인·검증 대기가 1건 이상 | 조치 목록, [패치 승인과 검증](PATCHES.md) |
| 참고 | 그 밖의 지표 | 자산 수, 미완료 총계, 로컬 목록의 긴급 CVE 등 |

위 기준은 운영 점검용 기본값입니다. NVD 경과 시간은 일반 보고서에서는 수집 시각, `--check`에서는 실행 시각 기준입니다. 긴급 CVE가 로컬 목록에 있어도 영향 여부는 자산별로 검증합니다. 패치 승인 대기에는 만료된 패치 예외가 포함됩니다. 미완료 조치의 SLA 분류에서는 완료와 유효한 예외를 제외합니다.

**예시 해석** — 내장 예시의 SLA 초과는 6건에서 3건으로 줄고, 패치 검증 대기는 1건에서 3건으로 늘었습니다. 두 값은 시점 간 순변화입니다. 실제 완료와 재발, SLA 준수율은 [월간 보고서](MONTHLY.md)의 이벤트로 확인하세요.

## 입력과 보관

- 관리자 다운로드는 세션·CSRF·역할 재확인과 감사 기록을 거칩니다. 서버 CLI는 서버에 접근할 수 있는 운영자용이며 웹 감사 이력을 남기지 않습니다. 기존 HTTPS `/metrics`의 Bearer 인증도 그대로 사용합니다. 세 경로는 같은 형식을 출력합니다.
- 입력은 최대 64 KiB의 UTF-8입니다. 기본 파일의 첫 줄은 `# CCE-OPS/1 <Unix 초> <32자리 범위 지문>`이며 나머지는 CCE의 레이블 없는 정수 게이지 15개입니다. Prometheus에서 재가공한 시계열이나 여러 대상이 섞인 파일은 지원하지 않습니다. 누락·중복·알 수 없는 지표와 모순된 합계는 오류로 처리합니다.
- 비교용 지문은 부서와 세션 서명 키에 의존합니다. 키 교체나 로컬 임시 키 재생성 후에는 새 비교 기준을 수집하세요. 서로 다른 설치의 키를 공유하지 마세요. 지문은 파일 변조나 발급자를 인증하지 않습니다. 신뢰한 경로에서 받은 파일만 사용하세요.
- JSON의 `metrics`는 원래 게이지, `delta`는 현재에서 이전 값을 뺀 증감입니다. 시각은 Unix 초로 제공하며 증감을 계산하지 않습니다. `block`과 `review`에는 확인할 지표 이름이 들어갑니다. 계정·호스트·IP·원본 XML·비교용 지문은 결과 보고서에 넣지 않습니다.
- 파일에는 내부 운영 현황이 담깁니다. 부서별 접근 권한과 보존 정책을 적용하세요. `-o`는 새 파일만 만들고 Unix에서는 소유자 전용 권한을 요청합니다. 저장 실패 시 부분 파일은 사용하지 마세요. CI 로그에 원문을 남기지 마세요.

## 적용과 복구

새 웹 버전을 먼저 검증한 후 [Grafana JSON](monitoring/grafana.json)을 가져오고 기존 패널과 비교하세요. 이전 대시보드 JSON은 보관합니다. 처음에는 결과만 검토하고 검증한 뒤 별도 작업에 `--check`를 연결하세요. 되돌릴 때는 해당 작업을 해제하고 기존 Grafana 정의와 웹 버전을 복원합니다. 이전 6개 지표만 있는 파일은 새 앱에서 거부합니다. 이번 변경에 필요한 DB 마이그레이션은 없습니다.
