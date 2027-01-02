# CCE Platform

[![CCE checks](https://github.com/nanamix/cce-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/nanamix/cce-platform/actions/workflows/ci.yml)

[애플리케이션 화면](#애플리케이션-화면) · [아키텍처](#아키텍처) · [시작하기](#시작하기) · [용어 각주](#용어-각주) · [변경 이력](CHANGELOG.md) · [보안 운영](SECURITY.md) · [배포](DEPLOYMENT.md) · [CCE Ops](CCE-OPS.md) · [FinOps](FINOPS.md)

CCE Platform[^cce]은 서버·컨테이너·데이터베이스의 보안 점검 결과를 자산별로 관리합니다. CSV·Excel·XML 보고서를 기준 버전별로 비교하고 취약점 배정부터 조치, 재점검, 승인까지 추적합니다. 대상 시스템의 보안 점검은 외부 Collector[^collector]에서 수행합니다.

## 설치 파일 다운로드

**점검 결과를 등록하고 관리하려면 Desktop만 설치하세요.** 두 제품 모두 Go, Rust, Cargo, Python을 따로 설치할 필요가 없습니다. 회사에서 접속 주소를 받았다면 브라우저에서 해당 주소로 로그인하세요.

| 내 PC | [Desktop v0.3.10](https://github.com/nanamix/cce-platform/releases/tag/desktop-v0.3.10) · 대시보드 | [CCE Ops v0.2.1](https://github.com/nanamix/cce-platform/releases/tag/v0.2.1) · 선택형 운영·비용 분석 |
|---|---|---|
| macOS Apple Silicon | [pkg](https://github.com/nanamix/cce-platform/releases/download/desktop-v0.3.10/cce-platform-0.3.10-darwin-arm64.pkg) | [zip](https://github.com/nanamix/cce-platform/releases/download/v0.2.1/cce-ops-v0.2.1-macos-arm64.zip) |
| macOS Intel | [pkg](https://github.com/nanamix/cce-platform/releases/download/desktop-v0.3.10/cce-platform-0.3.10-darwin-x86_64.pkg) | [zip](https://github.com/nanamix/cce-platform/releases/download/v0.2.1/cce-ops-v0.2.1-macos-x86_64.zip) |
| Windows x64 | [exe](https://github.com/nanamix/cce-platform/releases/download/desktop-v0.3.10/cce-platform-0.3.10-win32-x86_64.exe) | [zip](https://github.com/nanamix/cce-platform/releases/download/v0.2.1/cce-ops-v0.2.1-windows-x86_64.zip) |
| Ubuntu 24.04 x86_64 | [deb](https://github.com/nanamix/cce-platform/releases/download/desktop-v0.3.10/cce-platform-0.3.10-linux-x86_64.deb) | [tar.gz](https://github.com/nanamix/cce-platform/releases/download/v0.2.1/cce-ops-v0.2.1-linux-x86_64.tar.gz) |
| Ubuntu 24.04 ARM64 | [deb](https://github.com/nanamix/cce-platform/releases/download/desktop-v0.3.10/cce-platform-0.3.10-linux-arm64.deb) | [tar.gz](https://github.com/nanamix/cce-platform/releases/download/v0.2.1/cce-ops-v0.2.1-linux-arm64.tar.gz) |

**v0.3.9부터** [자동 업데이트 설정](docs/DESKTOP.md#desktop-자동-업데이트-설정)에서 새 버전 확인과 자동 다운로드를 켤 수 있습니다. 이전 버전은 한 번 직접 업데이트하세요. 설치는 사용자 승인 후 진행됩니다.

설치 전 표의 버전 링크에서 같은 이름의 `.sha256` 파일을 받아 검증하세요. [Desktop 설치와 첫 로그인](docs/DESKTOP.md) · [CCE Ops 압축 해제와 실행](docs/INSTALL.md)

> [!WARNING]
> macOS 설치 파일은 아직 Developer ID 서명과 Apple 공증을 받지 않아 실행이 제한될 수 있습니다.

| 하려는 작업 | 시작할 문서 |
|---|---|
| PC에 대시보드 설치 및 실행 | [macOS · Ubuntu · Windows 설치 가이드](docs/DESKTOP.md) |
| 자산 보호·서버 연동·서명 빌드 | [로드맵 운영 가이드](docs/ROADMAP.md) |
| Desktop과 사내 서버의 코드·배포 설정 분리 | [저장소 운영 가이드](docs/REPOSITORIES.md) |
| 첫 보고서 등록, 담당자 배정, 재점검 승인, 운영·비용 보고서 확인 | [사용자 가이드](docs/USER_GUIDE.md) |
| 로컬 환경 구성, 코드 탐색, 기능 변경과 테스트 | [개발자 가이드](docs/DEVELOPER_GUIDE.md) |

[운영 가이드](OPERATORS.md)는 조직·부서별 접근 제어, 통합 검색, 감사 로그와 Prometheus·Grafana 연동을 설명합니다.

[AWS 배포 구성](infra/README.md)은 ECS Fargate[^ecs]와 EKS[^eks]를 지원합니다. EKS는 관리형 노드 그룹을 기본으로 사용하며 `eks.mode = "auto"`를 지정하면 Auto Mode를 사용합니다.

## 애플리케이션 화면

웹 대시보드에서 기한을 넘긴 조치를 찾고, Rust 앱에서 이전 점검과 비교하거나 클라우드 비용을 분석합니다. 아래 화면은 각 기능을 별도의 합성 데이터로 실행해 캡처했습니다.

### 보안 대시보드

첫 실행 화면에서 **자산 관리 → 점검 기준 관리 → 보고서 업로드** 순서로 진행하세요. 보고서가 쌓이면 미완료·기한 초과·재점검 대기·조치 완료 카드를 눌러 해당 항목을 볼 수 있습니다. 담당자가 정한 예정일과 위험도별 SLA[^sla] 기한은 구분해 표시합니다.

![Desktop v0.3.8의 첫 보고서 등록 단계와 조치 현황 카드](docs/screenshots/dashboard.png)

### 점검 파일과 보고서 등록

**보고서 업로드**에서 CSV 또는 Excel(.xlsx) 양식을 받아 작성하세요. [작성 예시](docs/USER_GUIDE.md#첫-보고서-등록)를 참고하세요. 기존 XML도 지원합니다.

- **스크립트 다운로드**에서 파일 다시 검사를 누르면 SHA-256과 ZIP 구조를 확인합니다. 공개 설치본에는 점검 ZIP이 포함되지 않습니다. [승인된 ZIP 관리 방법](docs/USER_GUIDE.md#점검-스크립트-관리)을 참고하세요.
- **보고서 업로드 → 저장 전 형식 검사**에서 보고서를 등록하기 전에 IP 개수, 점검 항목 수와 중복 건수를 확인할 수 있습니다. 서로 다른 플랫폼의 항목이 섞이면 등록을 중단합니다.

### CCE Ops 운영 보고서

| [운영 점검 보고서 확대](docs/screenshots/operations.png) | [ECS FinOps 보고서 확대](docs/screenshots/finops.png) |
|---|---|
| [![SLA 초과와 긴급 미완료를 먼저 표시하는 CCE Ops 보고서](docs/screenshots/operations.png)](docs/screenshots/operations.png) | [![ECS 비용 할당 태그별 주간 비용과 서비스 CPU·메모리 사용률을 보여 주는 보고서](docs/screenshots/finops.png)](docs/screenshots/finops.png) |
| 두 시점의 증감과 우선순위를 비교합니다. 화면에서는 참고 지표를 숨겼습니다. | 최근 7일과 직전 7일의 비용을 비교합니다. 예상 절감액은 Compute Optimizer의 권고값입니다. |

## 아키텍처

### 보안 운영과 AWS 배포

내부 ALB[^alb]에서 HTTPS 요청을 받아 ECS Fargate 또는 EKS에서 Flask를 실행합니다. 점검·조치 이력은 기본적으로 전용 Multi-AZ RDS PostgreSQL[^rds]에 저장합니다. ECS에서는 [기존 클러스터·내부 ALB·Aurora 재사용](infra/README.md#ecs-기존-자원-재사용)을 각각 선택할 수 있습니다. 암호화된 XML 보고서는 기본적으로 EFS[^efs]에 보관합니다. [S3 저장소 설정](infra/README.md#보고서-저장소)을 선택하면 `report_bucket`으로 지정한 S3[^s3] 버킷에 HTTPS로 직접 저장합니다. Rust 앱은 HTTPS로 지표를 조회하거나 내보낸 파일을 읽습니다.

![CCE의 AWS 사설망 웹 서비스와 운영 지표 처리 경로](docs/architecture/platform.png)

[보안 운영 Draw.io 원본](docs/architecture/platform.drawio) · [구성요소별 책임과 신뢰 경계](docs/architecture/README.md)

### 멀티클라우드 FinOps

CCE Ops의 Rust Collector가 각 환경의 권한으로 사용률과 선택한 청구 데이터를 조회합니다. Rust 앱은 집계된 JSON을 읽고, 비용 귀속 범위[^scope]와 지표가 관측된 시간을 함께 표시합니다.

![Amazon ECS와 Google Cloud Run·GKE에서 Collector를 거쳐 Rust 로컬 보고서로 이어지는 흐름](docs/architecture/finops.png)

[FinOps Draw.io 원본](docs/architecture/finops.drawio) · [비용 귀속 기준과 실행 방법](FINOPS.md)

## Rust 운영 앱 · CCE Ops

[**v0.2.1 다운로드**](https://github.com/nanamix/cce-platform/releases/tag/v0.2.1) · [설치 및 SHA-256 검증](docs/INSTALL.md)

macOS와 Linux에서 ARM64·x86_64, Windows에서 x64를 지원합니다. XML 자동 전송은 Unix 전용입니다. `cce-ops` 하나로 지표 조회, 보고서 생성, [XML 전송](OPERATIONS.md)을 실행합니다. macOS 패키지에는 Finder 앱도 포함합니다. Flask 웹 서비스는 별도로 운영합니다.

[CCE Ops](CCE-OPS.md)는 운영 지표 15개를 로컬에서 분석합니다. SLA 기한과 담당자 조치 예정일을 구분하고, 긴급 미조치 항목과 알림 전송 실패를 우선 표시합니다. 승인과 증적 관리는 웹 애플리케이션에서 수행합니다.

[AWS Security Hub 연동](CCE-OPS.md#aws-security-hub-연동)을 활성화하면 지정 계정·리전의 심각도별 집계 4개를 추가합니다. `cce-ops collect ops --security-hub`로 조회합니다.

[FinOps 분석](FINOPS.md)[^finops]은 Amazon ECS, Cloud Run, GKE[^gke]의 주간 비용 변동과 CPU·메모리 사용률의 P95[^p95]를 평가합니다. `collect ecs`, `collect cloud-run`, `collect gke`로 직접 조회하거나 저장한 JSON을 다시 분석합니다.

ECS 분석에서 `--savings-plans`를 지정하면 연결 계정 전체의 [Savings Plans 지표](FINOPS.md#savings-plans)[^sp]를 함께 확인할 수 있습니다. 약정 이용률, 비용 충당률, AWS 권고에 따른 추가 구매 검토 비율을 표시합니다. `--target-coverage 90`을 추가하면 충당률 90%를 달성하려면 현재 미충당 비용 중 얼마를 전환해야 하는지 계산합니다.

압축을 푼 폴더에서 아래 예제를 실행하세요. Windows PowerShell에서는 `./cce-ops` 대신 `.\cce-ops.exe`를 사용하세요. 계정이나 컴파일러가 필요 없습니다. macOS에서는 Finder에서 **CCE Ops.app**을 열어도 됩니다.

```sh
./cce-ops --demo
./cce-ops --finops --demo
```

직접 빌드하려는 개발자는 [개발자 가이드](docs/DEVELOPER_GUIDE.md)를 참고하세요.

## 시작하기

다음은 웹 서버를 소스에서 직접 실행할 때의 절차입니다. Desktop 사용자는 건너뛰세요.

Python 3.11 이상에서 기본 DB는 SQLite입니다. 기존 CCE와 분리된 새 데이터 경로를 사용합니다. [PostgreSQL 및 Docker](DEPLOYMENT.md), [MySQL·MariaDB 및 DB 간 이전](DATABASE.md), [Amazon Aurora PostgreSQL·MySQL 연결](AURORA.md)을 지원합니다. 기존 설치의 스키마를 0015로 업그레이드하기 전 DB와 업로드 파일을 함께 백업하세요.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

세션 서명용 `CCE_SECRET_KEY`와 보고서 암호화용 `CCE_REPORT_KEY`는 별도로 관리합니다. 보고서 키는 [Fernet 형식](https://cryptography.io/en/latest/fernet/)으로 무작위 32바이트를 URL-safe Base64로 인코딩한 값입니다. 키를 잃으면 보관한 보고서를 복호화할 수 없습니다. 키 값은 저장소에 넣거나 터미널에 출력하지 마세요.

아래 예시는 저장소 밖의 환경 파일에 1Password 참조를 두는 경우입니다. 각 명령에 동일한 참조를 사용합니다.

```sh
op run --env-file "$HOME/.config/cce-platform/runtime.env" -- python init_db.py
op run --env-file "$HOME/.config/cce-platform/runtime.env" -- python run.py
```

최초 실행 시 관리자 `admin` 비밀번호를 두 번 입력하고 [로컬 로그인](http://127.0.0.1:5000/login)으로 접속합니다. 초기화는 Alembic으로 스키마를 최신 버전까지 올립니다. 기존 CCE의 버전 정보 없는 DB는 자동으로 변환하지 않습니다.

## 통합 로그인

Google, Microsoft Entra ID, GitHub, LinkedIn, AWS Cognito와 범용 OpenID Connect[^oidc]를 지원합니다. [공급자 등록과 운영 가이드](SSO.md)를 따라 HTTPS 주소와 사용할 앱을 설정하세요. 기본값은 모두 비활성입니다.

기존 계정으로 로그인한 뒤 **내 SSO 연결 → 연결하기**[^sso]를 선택합니다. 외부 인증 후 CCE 비밀번호와 필요한 인증기 코드로 연결을 확정합니다. 이후 해당 공급자로 로그인할 수 있습니다. CCE 권한과 추가 인증 정책은 유지됩니다.

## 접근 권한과 인증

운영용 `wsgi:production_app()`에는 다중 인증(MFA)[^mfa]을 위한 독립적인 `CCE_MFA_KEY`가 필요합니다. 업그레이드 시 **관리자 인증기를 먼저 등록한 후 서비스를 시작하세요.** [운영 절차](SECURITY.md)에 등록과 복구, 보고서 키 교체 방법이 있습니다. 로컬에서도 `CCE_REQUIRE_MFA=1`로 같은 정책을 적용할 수 있습니다. 이미 인증기를 등록한 계정은 로컬에서도 코드를 입력해야 합니다.

| 역할 | 보고서 조회·내보내기 | 조치 및 관리 | 운영 MFA |
|---|---|---|---|
| 일반·부서장 | 본인 | 배정된 항목 처리 | 등록 시 |
| 자산 담당자 | 본인 | 배정 항목 처리, 자산 등록·수정 | 필수 |
| 검토자 | 전체 조회, 내보내기 불가 | 전체 조치·이력 조회 전용, 증적 파일 다운로드 불가 | 필수 |
| 관리자 | 전체 | 사용자·역할·기준·자산·배정·승인 관리 | 필수 |

[보안 대시보드와 월간 보고서](MONTHLY.md)에서 SLA 기한, 긴급 CVE, 패치 승인·검증 대기 건수를 확인합니다. 관리자는 위험도별 기한을 설정하고 월간 집계를 PDF와 Excel로 내려받을 수 있습니다.

관리자는 **역할 및 인증 관리**에서 다른 계정의 인증기 등록 여부를 확인하고 역할을 변경합니다. 기존 세션은 변경 즉시 다음 요청부터 만료됩니다. 검토자로 변경하기 전 미완료 담당 건을 재배정하세요.

## 점검 흐름

1. 관리자가 **자산 관리**에서 플랫폼, IP와 선택 사항인 호스트 이름을 입력합니다.
2. **점검 기준 관리**에서 플랫폼·기준명·버전을 등록합니다. 기준이 변경되면 새 버전을 추가합니다.
3. 사용자가 **보고서 업로드**에서 플랫폼과 해당하는 버전을 선택합니다. 기준 버전은 사용자 지정 분류이며, 실제 준수 여부를 자동 인증하지 않습니다.
4. **이력 검색**에서 상세 결과를 확인합니다. 같은 플랫폼에서 식별 정보가 일치하고 후보가 하나면 자동 연결합니다. 중복·불일치·미연결 건은 관리자가 직접 검토하고 연결하거나 해제합니다.
5. 관리자는 자산 목록의 **점검 이력**에서 연결된 보고서를 봅니다. 연결된 자산은 보고서 연결을 해제한 후 식별자를 수정하거나 삭제할 수 있습니다.

일반 사용자와 부서장은 본인 보고서만 조회·내보내기 할 수 있습니다. 관리자는 모든 보고서와 공용 자산, 사용자 및 기준을 관리합니다. 보고서 상세의 **PDF 요약**, **Excel 상세**, **CSV 다운로드**는 각각 서버에서 권한을 재확인하고 요청을 감사 기록에 남깁니다.

- PDF는 보고서별 집계와 항목별 설명 요약을 20건씩 나눠 담습니다. 한국어 CID 글꼴을 지원하는 뷰어를 사용하세요.
- Excel은 점검 요약과 점검 항목 시트를 만듭니다. 긴 설명과 상세 데이터는 항목 ID와 분할 순서로 나누어 저장합니다. 입력값은 수식이나 자동 링크로 변환하지 않습니다.
- 내보낸 파일은 평문입니다. 승인된 위치에 보관하고 사용 후 별도 보존 정책을 적용하세요.

지원 형식은 Linux, Windows, Nginx, Apache, MariaDB, Docker, Kubernetes 마스터·워커입니다. 원본 XML은 암호화하고 설명·상세 데이터는 민감정보 패턴을 가린 후 암호화합니다. 자산과 보고서의 IP·호스트명은 보고서 키로 암호화하고, 점검 판정은 평문으로 저장합니다.

## 컴플라이언스 기준 관리

관리자가 **점검 기준 관리 → 통제 연결**에서 KISA, ISMS-P, ISO 27001, CIS 또는 CUSTOM을 선택하고, 직접 검토한 체계 버전·통제 번호·통제명과 XML 코드를 연결합니다. 같은 통제에 여러 코드를 연결할 수 있습니다. 공식 매핑이나 인증 판정은 제공하지 않습니다.

ISMS-P 또는 ISO 27001 연결을 확정한 뒤 등록한 보고서는 관리자가 **통제별 증적 ZIP**을 내려받을 수 있습니다. 체계와 버전, 통제 번호 및 판정은 `index.xlsx`에서, 항목별 결과 건수와 누락 여부는 `controls/` 아래 JSON에서 확인하세요. 통제별 파일명은 순번으로 생성합니다. 보고서별 최대 1,000개 통제를 지원합니다.

`manifest.json`에는 보고서·자산·기준 ID, 기준 버전, 매핑 확정 시각, 점검·업로드·생성 시각(KST), 판정 규칙과 각 파일의 SHA-256이 있습니다. 실제 점검 시각을 기록하지 않은 경우 `null`입니다. 해시는 압축 해제 후 파일을 대조하는 용도입니다. 발급 주체를 증명하는 전자서명은 포함하지 않습니다.

1. 초안에서 연결을 추가하거나 해제합니다. 예를 들어 CUSTOM 2026의 A.1에 Linux 코드 U-01과 U-02를 연결합니다.
2. **연결 확정**을 누르면 이 버전의 연결은 고정됩니다. 수정하려면 새 점검 기준 버전을 만드세요. 확정 전 등록한 보고서는 그대로 유지됩니다.
3. 확정한 기준 버전을 선택해 새 XML을 올리면 상세 화면과 Excel의 **통제별 결과** 시트에서 참고 결과를 확인할 수 있습니다.

| 연결된 코드의 결과 | 참고 결과 |
|---|---|
| 한 건 이상 Weak | 취약 |
| 모든 코드가 정확히 한 번씩 Good | 양호 |
| 그 외 누락·중복·정보성 결과 등 | 확인 필요 |

## 정기 점검과 일일 알림

[CVE 정보와 증분 갱신](CVE.md)[^cve]에서 NVD[^nvd] 변경분을 주기적으로 가져오도록 설정할 수 있습니다. CVSS[^cvss] 심각도와 KEV[^kev] 등재 여부를 함께 확인합니다.

**자산 관리 → 설치 제품**에서 [CycloneDX·SPDX 형식의 SBOM](PRIORITY.md)[^sbom]을 검토한 뒤 제품을 일괄 등록할 수 있습니다. [자산별 패치 후보와 외부 이슈](PRIORITY.md)에서 설치 제품과 공급사 공지의 영향 버전을 대조하고 KEV·심각도 기준의 우선순위를 확인합니다. 승인된 요청은 운영자가 Jira Cloud와 GitHub Issues로 보낼 수 있습니다.

[CVE 조치 이력과 패치 승인](PATCHES.md)에서 자산별 요청, P1 이중 승인, P2~P4 예외 만료[^priority], 적용 결과와 최종 검증을 관리합니다. 신규 긴급 CVE 알림은 채널을 선택해 별도로 실행합니다.

[백업과 복원](BACKUP.md)에서 DB와 XML의 암호화 백업, 주기 실행, 무결성 검증 및 복구 절차를 확인하세요.

[운영 가이드](OPERATIONS.md)에 에이전트 등록, 점검 XML 자동 수집, 예약 실행 및 Slack·Discord·Teams·이메일 설정을 정리했습니다. 관리자는 **정기 점검·알림**에서 첫 점검 대기, 점검 지연, 키 만료와 채널별 발송 결과를 확인할 수 있습니다. 검토자도 조회 가능합니다. 설치만으로 수집이나 외부 전송이 시작되지는 않습니다.

## REST API

[API v1 사용법](API.md)에 세션 로그인, 보고서 제출, 보고서·조치·기준·자산 조회와 권한을 정리했습니다. 웹과 같은 인증 및 접근 정책을 사용합니다. DB와 스키마 상태는 `GET /healthz`로 확인합니다.

## 조치 관리와 재점검

기존 설치는 [업그레이드 주의사항](SECURITY.md)을 확인하고 백업 복사본에서 먼저 같은 환경으로 `python init_db.py`를 실행하세요. 스키마 0004는 이전 보고서의 실제 점검 일시를 빈 값으로 유지합니다. 기존 보고서를 일괄 처리하지 않습니다. 관리자가 보고서 상세에서 자산 연결을 확인하고 저장하면 해당 보고서의 취약 항목을 등록할 수 있습니다.

1. **등록** — 업로드 시 자산이 연결되고 기준 버전이 지정된 `Weak` 항목을 조치 목록에 추가합니다. 보류된 보고서는 관리자가 연결을 저장할 때 처리합니다. 같은 자산·기준 버전·항목 코드는 한 건으로 관리합니다.
2. **담당 지정** — 관리자가 위험도와 담당 계정을 지정합니다. 조치 기한을 비우면 SLA 기한을 사용합니다. 미분류는 기한을 직접 입력하세요. 담당자는 자신의 조치 항목에서 조치를 시작하고 변경 근거를 입력하여 재점검을 요청합니다. 필요하면 UTF-8 텍스트 파일 하나를 첨부합니다.
3. **재점검** — 새 XML을 등록할 때 실제 점검 일시를 한국 시간으로 입력하세요. 이 시각은 사용자가 입력하며 서버가 실제 수행을 보증하지 않습니다. 같은 자산·기준 버전에서 요청 이후에 점검한 점검 일시가 명시된 최신 보고서 한 건에 해당 항목이 하나만 있고 결과가 `Good`이어야 완료 후보가 됩니다. 시각이 같아 보고서를 구별할 수 없거나 결과가 누락·중복되면 새 점검이 필요합니다.
4. **완료** — 관리자가 보고서를 검토하고 근거를 입력해 승인하거나 보완을 요청합니다. 대기 중 다시 취약하면 조치 중으로 돌아갑니다. 완료 근거보다 늦은 점검에서 `Weak`가 나오면 재발 횟수를 올리고 기존 이력을 보존한 채 다시 배정합니다. 점검 일시가 없는 결과는 완료나 재발을 확정하지 않습니다.
5. **예외** — 관리자가 사유와 만료일을 입력합니다. 한국 시간으로 만료일이 지나면 별도 배치 없이 미완료와 예외 만료 목록에 표시됩니다. 담당자를 다시 배정하거나 근거를 남겨 예외를 재검토합니다.

## 대시보드

관리자와 검토자는 전체, 그 외 사용자는 자신에게 배정된 조치만 봅니다. 상태와 위험도를 선택하면 해당 목록이 열립니다.

- 미완료는 완료와 유효한 예외를 제외합니다. 조치 기한이 오늘보다 이르면 기한 초과로 집계합니다.
- 최근 6개월 표는 한국 시간 기준으로 신규 발견·완료 승인·재발과 긴급 또는 높음으로 배정된 횟수를 집계합니다. 재배정을 포함합니다. 스키마 0007 이전에 배정 당시 위험도를 남기지 않은 건은 별도로 표시합니다.
- 누적 재발 건수는 전체 재발 횟수입니다. 상세 목록은 재발한 항목별로 한 번씩 표시합니다.
- 관리자 점검률은 현재 보관 중인 보고서에 연결된 고유 자산 수를 전체 자산 수로 나눕니다. 보고서 보존 기간과 연결 변경에 따라 달라집니다.

## 검증

```sh
python -m pip install -r requirements-dev.txt -r requirements-prod.txt
python -m pip check
python -m pytest -q -W error
# Test isolated PostgreSQL 17, MySQL 8.4 and MariaDB 11.8 containers
# Docker로 격리된 PostgreSQL 17, MySQL 8.4, MariaDB 11.8 검증
python -m pytest -q -W error --postgres
python -m pytest -q -W error --mysql
python -m pytest -q -W error --mariadb
ruff check .
ruff format --check .
node --check static/js/main.js
python scripts/check_git_data.py
python scripts/check_git_data.py --history
# Verify the Rust and Flask integration / Rust 앱과 Flask 연동 검사
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo build --locked --release
TEST_CCE_OPS=1 python -m pytest -q -W error tests/test_ops.py
```

운영용 Gunicorn은 Unix 계열 환경을 사용합니다. 테스트는 임시 DB, 임시 키와 합성 데이터를 사용합니다. GitHub Actions는 네 DB의 테스트, 정적 검사, Compose 구성 확인과 이미지 빌드를 실행합니다. 이미지 게시와 서비스 배포는 수행하지 않습니다.

## 출처와 운영

[기존 CCE 프로젝트](https://github.com/leeyj/CCE)와 [nanamix/CCE의 보안 개선 버전](https://github.com/nanamix/CCE/commit/42bba70bcd52bfca42ed6f73460d66025fd27f15)을 기반으로 독립적인 Git 이력에서 개발합니다. 기존 점검 자료, DB, 점검 스크립트 ZIP과 과거 커밋은 포함하지 않습니다.

운영 설정과 복구 절차는 [보안 운영 안내](SECURITY.md)를 참고하세요.

## 용어 각주

아래 설명은 CCE에서 각 용어를 사용하는 범위를 기준으로 합니다.

[^cce]: **CCE Platform**은 점검 결과와 조치 이력을 관리하는 웹 서비스입니다. **CCE Ops**는 운영 지표와 클라우드 사용량을 조회하고 분석하는 Rust 앱입니다.
[^collector]: **Collector**는 지정한 환경에서 점검 결과나 지표를 가져오는 프로그램입니다. FinOps Collector는 클라우드별 권한으로 사용률과 비용을 조회합니다.
[^ecs]: **Amazon Elastic Container Service**는 컨테이너를 태스크 단위로 실행합니다. 이 프로젝트는 Fargate를 사용해 실행 호스트를 AWS에 맡깁니다.
[^eks]: **Amazon Elastic Kubernetes Service**는 AWS의 관리형 Kubernetes 서비스입니다. [노드 운영 방식](infra/README.md#실행-환경-선택)은 관리형 노드 그룹과 Auto Mode 중에서 선택합니다.
[^sla]: **Service Level Agreement**는 서비스 수준 협약입니다. CCE에서는 [위험도별 조치 기한](MONTHLY.md)을 계산하는 기준입니다. 담당자가 지정한 예정일과 따로 추적합니다.
[^alb]: **Application Load Balancer**는 승인된 네트워크에서 들어오는 웹 요청을 애플리케이션으로 전달합니다.
[^rds]: **Amazon Relational Database Service**는 관리형 관계형 데이터베이스 서비스입니다. AWS 배포 구성에서는 PostgreSQL을 사용합니다.
[^s3]: **Amazon Simple Storage Service**는 객체 단위로 데이터를 저장합니다. CCE는 전용 비공개 버킷에서 보고서 암호문을 관리합니다.
[^sp]: **Savings Plans**는 일정 기간 시간당 사용 금액을 약정하는 AWS 할인 제도입니다. 이용률은 약정 중 사용한 비율이고 충당률은 적용 대상 비용 중 약정으로 충당한 비율입니다.
[^efs]: **Amazon Elastic File System**은 여러 태스크나 Pod에서 같은 보고서 파일을 읽을 수 있도록 연결하는 공유 파일 시스템입니다.
[^scope]: **비용 귀속 범위**는 집계에 포함한 청구 항목의 범위입니다. 여러 서비스가 하나의 태그를 공유하면 해당 태그의 합계에는 다른 서비스의 비용도 포함됩니다.
[^finops]: **FinOps**는 운영·개발·재무 담당자가 사용량과 비용을 함께 살펴 리소스 변경을 결정하는 방식입니다. CCE Ops는 주간 비용과 사용률을 함께 표시합니다.
[^gke]: **Google Kubernetes Engine**은 Google Cloud의 관리형 Kubernetes 서비스입니다. CCE Ops는 GKE 네임스페이스 또는 Cloud Run 서비스 단위로 분석합니다.
[^p95]: **95번째 백분위수**입니다. 관측값을 낮은 순서로 정렬했을 때 약 95%가 이 값 이하입니다. 관측 시간이 부족하면 해당 기간의 부하를 대표하는지 확인해야 합니다.
[^oidc]: **OpenID Connect**는 외부 인증 공급자가 확인한 사용자 신원을 애플리케이션에 전달하는 인증 표준입니다.
[^sso]: **Single Sign-On**은 하나의 인증 계정으로 여러 서비스에 로그인하는 방식입니다. CCE 내부 권한은 연결한 계정의 역할을 따릅니다.
[^mfa]: **Multi-Factor Authentication**은 두 가지 이상의 인증 요소를 요구합니다. CCE는 계정 비밀번호와 인증기 코드를 사용합니다.
[^cve]: **Common Vulnerabilities and Exposures**는 공개된 취약점을 공통 식별자로 구분합니다. 같은 취약점도 설치 버전에 따라 자산별 영향이 다를 수 있습니다.
[^nvd]: **National Vulnerability Database**는 미국 NIST가 운영하는 취약점 데이터베이스입니다. CCE는 변경된 항목을 가져와 저장된 정보를 갱신합니다.
[^cvss]: **Common Vulnerability Scoring System**은 취약점의 기술적 심각도를 점수로 표현합니다.
[^kev]: **Known Exploited Vulnerabilities**는 실제 악용 사례가 확인된 취약점을 미국 CISA가 정리한 목록입니다.
[^sbom]: **Software Bill of Materials**는 제품에 포함된 소프트웨어 구성요소와 버전을 기록한 명세서입니다. CCE는 CycloneDX와 SPDX의 JSON 형식을 지원합니다.
[^priority]: **P1~P4**는 [패치 검토 우선순위](PRIORITY.md)입니다. KEV 등재 또는 긴급 항목은 P1, 높음 또는 미평가는 P2, 중간은 P3, 낮음 또는 없음은 P4입니다.
