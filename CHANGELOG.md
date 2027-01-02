# 변경 이력

사용자 기능, 운영 절차와 호환성에 영향을 주는 변경을 기록합니다. 릴리스 태그가 없는 변경은 커밋 날짜와 참조로 구분합니다.

## [CCE Ops v0.2.1](https://github.com/nanamix/cce-platform/releases/tag/v0.2.1)

- Windows x64용 휴대용 ZIP과 체크섬을 추가했습니다. XML 자동 전송은 macOS와 Linux에서만 지원합니다.
- 압축 해제 후 개발 도구 없이 예제 보고서를 실행하는 검사를 추가했습니다.

## [CCE Ops v0.2.0](https://github.com/nanamix/cce-platform/releases/tag/v0.2.0) · 2026-12-26

- ECS, CloudWatch, Compute Optimizer, Cost Explorer, Savings Plans, Security Hub, Cloud Run과 GKE 조회를 Rust 실행 파일에 통합했습니다.
- `collect ops`는 HTTPS로 운영 지표를 읽습니다. `agent`는 XML 전송 후보를 로컬에서 확인하고 `--send`를 지정하면 전송합니다.
- [macOS와 Linux용 패키지](docs/INSTALL.md)는 각각 ARM64·x86_64를 지원합니다. macOS 앱에서는 파일 분석과 클라우드 직접 조회를 선택할 수 있습니다.
- 기존 Python FinOps 명령, XML 에이전트와 Flask의 Security Hub 옵션은 `PATH` 또는 `CCE_OPS_BIN`에서 Rust 실행 파일을 찾습니다. 기존 예약 작업을 이전할 때 실행 경로를 먼저 설정하세요.

## 플랫폼 변경 이력

### [Desktop v0.3.10](https://github.com/nanamix/cce-platform/releases/tag/desktop-v0.3.10)

- 보고서 업로드에서 CSV와 Excel(.xlsx) 양식을 내려받아 자산별로 최대 500건의 점검 결과를 등록할 수 있습니다.
- IP 주소, 항목 ID, 판정 및 Excel 수식 오류를 저장 전에 행 번호와 함께 안내합니다.
- 기존 XML 업로드를 지원합니다. CSV와 Excel은 XML로 변환해 암호화하며 원본 표는 별도로 보관하세요.
- macOS 설치 파일도 아직 서명·공증 전이라 실행이 제한될 수 있습니다.

### [Desktop v0.3.9](https://github.com/nanamix/cce-platform/releases/tag/desktop-v0.3.9)

- 시작 시와 실행 중 24시간마다 Desktop 정식 버전을 확인하고, 자동 다운로드를 별도로 선택할 수 있습니다.
- 운영체제와 CPU에 맞는 설치 파일을 받아 GitHub 해시와 배포 체크섬을 대조합니다. 사용자가 설치를 승인하면 파일을 다시 검증하고 앱을 종료한 뒤 시스템 설치 프로그램을 엽니다.
- v0.3.8 이하에서는 한 번 직접 업데이트해야 합니다. CCE Ops와 점검 ZIP은 대상에서 제외됩니다.

### [Desktop v0.3.8](https://github.com/nanamix/cce-platform/releases/tag/desktop-v0.3.8)

- 민트 색상과 아이콘을 적용하고 잠금창, 대시보드, 점검 메뉴와 모바일 배치를 개선했습니다.
- ZIP 구조와 변경 이력을 확인하고 XML을 등록하기 전에 형식과 중복 항목을 확인할 수 있습니다.
- 개발 도구가 없는 환경에서 기동을 확인하는 패키지 검사를 추가했습니다.

### [Desktop v0.3.7](https://github.com/nanamix/cce-platform/releases/tag/desktop-v0.3.7)

- 점검 ZIP의 미설치, 검증 실패, 배포 보류를 구분하고 다운로드 직전에 다시 검증합니다.
- 공개 설치본에는 ZIP이 포함되지 않습니다. [사용자 가이드](docs/USER_GUIDE.md)의 별도 폴더에서 관리하세요.

### [Desktop v0.3.6](https://github.com/nanamix/cce-platform/releases/tag/desktop-v0.3.6)

- 자산 등록과 수정 시 IPv4·IPv6 입력 오류를 바로 안내하고 서버에서도 검증합니다.
- 플랫폼을 45종으로 확대하고 직접 입력을 추가했습니다. 기존 XML 점검 연동 7종과 자산 관리 전용 플랫폼을 구분합니다.
- 첫 보고서 등록 안내에서 XML 연동 가능한 자산이 있는지 확인합니다.

### [Desktop v0.3.5](https://github.com/nanamix/cce-platform/releases/tag/desktop-v0.3.5)

- 앱 시작 시 잠금 파일 오류를 수정하고 첫 실행과 재실행 검사를 추가했습니다.
- 한글 잠금 암호와 글자 수 안내, 주소 복사 및 수동 업데이트 확인을 추가했습니다.
- USB FIDO2 보안키를 선택 등록할 수 있습니다. 등록 전 [호환 조건과 복구 절차](docs/DESKTOP.md)를 확인하세요.
- 처음 사용하는 분을 위한 샘플과 단계별 안내를 추가했습니다. 월간 보고서는 집계 대상 이력이 있는 종료된 월에만 생성합니다.
- 검색·등록 화면의 정렬과 모바일 표시를 개선하고 역할과 SLA 변경 전 확인 절차를 추가했습니다.

### 추가

- [ECS 배포 모듈](infra/README.md#ecs-기존-자원-재사용)에서 기존 클러스터, 내부 ALB의 HTTPS 리스너와 Aurora MySQL·PostgreSQL을 각각 선택할 수 있습니다. 공유 리스너에는 호스트와 접근 대역을 제한한 규칙을 추가합니다. Aurora 사용 시 태스크별 CA 파일로 Writer의 TLS 인증서를 검증합니다.

- [사용자 가이드](docs/USER_GUIDE.md)에 Linux 점검 결과 등록부터 재점검 승인까지의 실습을, [개발자 가이드](docs/DEVELOPER_GUIDE.md)에 로컬 실행과 변경 범위별 검증 절차를 추가했습니다.
- [보고서 저장소](infra/README.md#보고서-저장소)에 S3를 추가했습니다. ECS와 EKS 모두 EFS가 기본입니다. S3 선택 시 업로드, 백업 검증, 키 교체와 보존 기간 정리에 같은 버킷을 사용합니다.
- [Savings Plans](FINOPS.md#savings-plans)의 이용률·충당률, 목표 대비 전환 비율과 Compute 구매 권고를 Rust 보고서에 표시합니다.

- [애플리케이션 화면](README.md#애플리케이션-화면)에 합성 데이터로 실행한 웹 대시보드와 Rust 운영·FinOps 보고서를 추가합니다. [아키텍처](README.md#아키텍처)에서 AWS 배포 및 멀티클라우드 비용 분석 경로와 편집 원본을 확인할 수 있습니다. [용어 각주](README.md#용어-각주)에서 운영·비용·보안 용어를 설명합니다.

- [CCE Ops](CCE-OPS.md)에서 운영 지표 15개를 분석하고 두 시점의 SLA, 취약점 조치와 알림 전송 결과를 비교합니다. Rust CLI와 macOS 앱에서 텍스트, JSON 또는 HTML 보고서를 생성합니다.
- AWS Security Hub의 미해결 탐지 집계 4개를 선택적으로 추가합니다. 자동화에서 `--require-security-hub`로 필수 입력을 지정할 수 있습니다.
- [FinOps](FINOPS.md)에서 AWS ECS, Google Cloud Run과 GKE의 7일 비용 추세와 CPU·메모리 사용률을 분석합니다. ECS Fargate는 Compute Optimizer 권고와 할인 반영 월 예상 절감액 조회를 지원합니다.
- [AWS 인프라](infra/README.md)에 ECS Fargate와 EKS 배포 구성을 추가합니다. EKS의 기본 노드 구성은 관리형 노드 그룹이며 Auto Mode를 별도로 선택할 수 있습니다.

### 변경 및 호환성

- 소스 코드, 배포 설정과 테스트의 설명 주석을 영어와 한국어로 병기했습니다. 도구 지시문과 자동 생성 잠금 파일은 기존 형식을 유지합니다.

- 기존 CCE 운영 지표 형식을 유지합니다. Security Hub 확장 형식은 `CCE-OPS/2`, FinOps 입력은 `cce-finops/1`을 사용합니다.
- ECS 서비스가 비용 할당 태그 `CCEWorkload`를 신규 태스크에 전파합니다. 청구 계정에서 태그를 활성화하고 비용 귀속 범위를 확인해야 합니다.
- 운영 웹 서버에서 `CCE_ALB_HEALTH=1`을 지정하면 HTTPS GET `/healthz`에 한해 ALB의 IP 기반 Host를 허용합니다.
- 데이터베이스 스키마는 0014를 유지합니다. 클라우드 연동 패키지는 선택 의존성이며 웹 서비스에 별도 자격증명을 추가하지 않습니다.

### 검증

- AWS provider 6.75.0 잠금 파일에 Linux AMD64 패키지 체크섬을 추가해 GitHub Actions에서 Terraform 초기화 후 검증이 실패하던 문제를 수정했습니다.
- CI에 Rust 검사, Terraform 모의 계획, EKS 두 모드의 Helm 렌더링과 격리 컨테이너 HTTPS 기동 검증을 추가합니다. 실제 클라우드 배포와 비용 조회는 CI 범위에서 제외합니다.

## 2026-12-24

### 보안 운영과 거버넌스

- 조직·부서별 데이터 격리, 통합 검색, 감사 무결성 검증과 Prometheus 지표를 추가했습니다. [3f2e20e](https://github.com/nanamix/cce-platform/commit/3f2e20e7b5ef99b10b28b88d902b313070e7712c)
- SBOM 등록, 자산별 CVE 매칭, 위험도 기반 패치 승인, 통제 증적 ZIP과 Jira·GitHub 연동을 추가했습니다. [cca6ae3](https://github.com/nanamix/cce-platform/commit/cca6ae3531a627aee0f51be8ca6299c34d611e79) · [8658d23](https://github.com/nanamix/cce-platform/commit/8658d2353bc7213340cea8d9a3648c0ed9138749)
- NVD 증분 동기화, CVSS·KEV 조회, 패치 이력과 긴급 알림, SLA 대시보드 및 월간 보고서를 추가했습니다. [f8c1c56](https://github.com/nanamix/cce-platform/commit/f8c1c5692b6c2092b5244c1494fe78ad23e97f33) · [d0a06f3](https://github.com/nanamix/cce-platform/commit/d0a06f3fd6888c4d22413c18b8fe447e2e036f68) · [681be00](https://github.com/nanamix/cce-platform/commit/681be00078e86aaab724b22c17e7e07cf83142d9)

### 배포와 데이터 관리

- MySQL·MariaDB 및 Aurora 연결, DB 이전 검증과 암호화 백업·복원을 지원합니다. [5615a17](https://github.com/nanamix/cce-platform/commit/5615a1715ae0b273604c55496b5ad75b59f141bd) · [65297db](https://github.com/nanamix/cce-platform/commit/65297dbe62d6edb25091bc4162d9160a37593408)
- 통제 기준 매핑, REST API, PostgreSQL, Docker, 자산별 XML 에이전트와 정기 점검·알림을 추가했습니다. [9aa9ed8](https://github.com/nanamix/cce-platform/commit/9aa9ed8ef54256ebd3d9c86828018fb58d925b90) · [3129d13](https://github.com/nanamix/cce-platform/commit/3129d131063c021004665378a530b8ba8d1e3587)
- MFA, 계정 역할 관리, 보고서 키 교체, PDF·Excel 내보내기와 OIDC 통합 로그인을 추가했습니다. [e67c32c](https://github.com/nanamix/cce-platform/commit/e67c32cccf836b5a3d8779505eba1a4269ad11ef) · [e3c0d0f](https://github.com/nanamix/cce-platform/commit/e3c0d0f891803284cba8d7076a51fce05aa6f819)
- 보고서 보호, 자산 식별, 점검 기준 관리, 취약점 조치와 재점검 승인을 구현했습니다. [28e176b](https://github.com/nanamix/cce-platform/commit/28e176ba8373ba71cc181c4d30f82c728d6ad8a3) · [b9443a8](https://github.com/nanamix/cce-platform/commit/b9443a82e98bbcd8131c6a94916c282538717089)

기존 설치는 [스키마 업그레이드 절차](DEPLOYMENT.md)와 [복구 절차](BACKUP.md)를 확인하세요.
