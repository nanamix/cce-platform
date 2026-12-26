# CCE Platform 개발자 가이드

[프로젝트 홈](../README.md) · [사용자 가이드](USER_GUIDE.md) · [아키텍처](architecture/README.md) · [API v1](../API.md) · [변경 이력](../CHANGELOG.md)

처음 기여한다면 **합성 데이터로 테스트를 실행한 뒤**, 변경할 기능의 진입점과 검증 기준을 찾으세요. 웹 화면을 직접 확인할 때만 로컬 DB와 로그인 계정을 준비합니다. 아래 명령은 저장소 루트의 Bash 또는 zsh에서 실행합니다.

## 1. 첫 빌드와 테스트

Python 3.11 이상(CI는 3.12), Rust 2024 에디션을 지원하는 Cargo, rustfmt, Clippy를 사용합니다. 처음 설치할 때 Python 패키지와 Rust 의존성을 내려받습니다.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt -r requirements-prod.txt
python -m pip check
python -m pytest -q -W error tests/test_findings.py tests/test_report_storage.py
```

[테스트 설정](../tests/conftest.py)은 각 테스트에서 기존 `CCE_*` 환경 변수를 제거합니다. 기본 DB는 임시 SQLite입니다. 보고서 저장소 테스트는 S3 응답을 모의 처리합니다.

```sh
cargo test --locked
cargo build --release --locked
target/release/cce-ops --demo
target/release/cce-ops --finops --demo --format json
TEST_CCE_OPS=1 python -m pytest -q -W error tests/test_ops.py tests/test_finops.py
```

첫 예제는 두 시점의 운영 지표를 비교하고, 두 번째는 합성 ECS 비용 보고서를 JSON으로 출력합니다. 마지막 명령은 방금 빌드한 실행 파일로 Python과 Rust의 연동을 검사합니다. macOS 앱 패키징은 [CCE Ops](../CCE-OPS.md)를 참고하세요.

## 2. 로컬 웹 실행

### 개발 DB 분리

새 터미널에서 기존 설정 **이름만** 확인합니다. 출력이 있다면 기존 서비스 설정을 상속하지 않는 셸에서 시작하세요. [DB 선택 코드](../CCE/db_config.py)는 PostgreSQL·MySQL·Aurora 연결 설정이 있으면 로컬 데이터 경로를 지정해도 외부 DB를 선택할 수 있습니다.

```sh
source .venv/bin/activate
python -c 'import os; print(*sorted(k for k in os.environ if k.startswith("CCE_")), sep="\n")'
```

1Password CLI를 사용할 경우 저장소 밖의 `$HOME/.config/cce-platform/dev.env`에 다음 두 **참조**만 둡니다. 예시의 보관함·항목·필드명은 개발용 항목에 맞춥니다. 세션 서명 키는 32자 이상, 보고서 키는 무작위 32바이트를 URL-safe Base64로 인코딩한 Fernet 키입니다. 두 값은 서로 달라야 합니다.

```dotenv
CCE_SECRET_KEY=op://Development/CCE/session-key
CCE_REPORT_KEY=op://Development/CCE/report-key
```

```sh
umask 077
dev_env="$HOME/.config/cce-platform/dev.env"
CCE_DATA_DIR="$(mktemp -d "${TMPDIR:-/tmp}/cce-dev.XXXXXXXX")" &&
export CCE_DATA_DIR &&
op run --env-file "$dev_env" -- python init_db.py &&
op run --env-file "$dev_env" -- python run.py
```

처음에는 `admin` 비밀번호(15~256자)를 두 번 입력합니다. [로컬 로그인](http://127.0.0.1:5000/login)에서 [첫 보고서 등록](USER_GUIDE.md#첫-보고서-등록)의 XML 두 건으로 조치 흐름을 재현합니다. 다른 터미널에서 아래 명령으로 HTTP 200과 `{"status":"ok"}`를 확인하세요.

```sh
curl --fail --silent --show-error http://127.0.0.1:5000/healthz
```

`Ctrl+C`로 서버를 중지합니다. 위의 `mktemp`를 다시 실행할 때마다 새 디렉터리가 생깁니다. 같은 데이터를 다시 열려면 기존 `CCE_DATA_DIR`과 키를 유지하고 `run.py`만 다시 실행하세요. 임시 디렉터리는 장기 보관에 적합하지 않습니다.

## 3. 변경할 코드를 찾는 방법

| 변경 대상 | 먼저 읽을 코드 | 가까운 테스트 |
|---|---|---|
| 앱 생성·인증 | [앱 팩토리](../app.py), [인증](../CCE/auth.py), [테넌트 분리](../CCE/tenants.py), [운영 진입점](../wsgi.py) | [접근 제어](../tests/test_access.py), [SSO](../tests/test_sso.py) |
| XML 제출·조회 | [웹](../CCE/reports.py), [API](../CCE/api.py), [파서와 저장](../CCE/upload_processors.py), [자산 매칭](../CCE/inventory.py) | [웹](../tests/test_app.py), [API와 통제](../tests/test_api_controls.py) |
| 조치·재점검 | [요청과 권한](../CCE/findings.py), [상태 전이](../CCE/remediation.py), [상세 화면](../templates/finding_detail.html) | [조치 시나리오](../tests/test_findings.py) |
| DB와 암호화 파일 | [모델](../CCE/models.py), [암호화](../CCE/protection.py), [저장소](../CCE/report_storage.py) | [저장소](../tests/test_report_storage.py), [키 교체](../tests/test_rotation.py), [이관·복구](../tests/test_transfer.py) |
| 보안 운영 지표 | [서버 집계](../CCE/insights.py), [Rust 입력](../rust/snapshot.rs), [판정](../rust/metrics.rs), [출력](../rust/report.rs) | [서버 지표](../tests/test_insights.py), [연동](../tests/test_ops.py) |
| 비용 분석 | [ECS](../CCE/ecs_finops.py), [Savings Plans](../CCE/savings_plans.py), [GCP](../CCE/gcp_finops.py), [Rust 분석](../rust/finops.rs) | [Collector](../tests/test_finops.py), [Rust](../rust/tests.rs) |

### 예제 A. XML 형식을 추가할 때

1. [파서](../CCE/upload_processors.py)의 `FORMATS`에서 요소명·속성명·항목 접두사를 확인합니다. Linux는 `Code` 요소의 `id` 속성에서 `U-01` 형태를 찾습니다. 주소는 `ipAddress`의 `inet` 값을 읽습니다. 새 형식의 대소문자와 주소 표현을 합성 XML로 먼저 테스트합니다.
2. `parse_report()`가 올바른 항목을 추출하고, 다른 플랫폼·빈 결과·잘못된 주소를 거부하는지 확인합니다. [업로드 양식](../templates/xml_upload_content.html)의 시스템과 기준 버전, 자산 등록 화면의 플랫폼 선택도 확인합니다.
3. 웹 `POST /upload_ajax`와 API `POST /api/v1/reports`가 같은 결과를 만드는지 비교합니다. API는 세션 쿠키와 `X-CSRFToken`을 사용하며 로그인 후 새 토큰을 받아야 합니다. 성공한 API 등록은 HTTP 201을 반환합니다.
4. 저장 실패를 모의해 DB 행이나 잘못된 객체가 남는지 검사합니다. 검토자의 등록 차단, 다른 사용자의 보고서 접근 제한, 응답에서 원문과 민감정보가 제외되는지도 검증합니다.

### 예제 B. 완료 승인 조건을 수정할 때

`findings.py`에서 접근 범위와 제출한 `version`을 검사한 후 `remediation.py`가 상태를 변경합니다. 다른 요청이 먼저 반영됐다면 HTTP 409를 반환합니다. [쓰기 잠금](../CCE/database.py)과 감사 이벤트, 커밋을 같은 작업 단위로 유지합니다.

재점검은 같은 자산·기준 버전에서 요청과 마지막 취약 판정 이후의 최신 점검을 사용합니다. 그 시각의 보고서가 하나이고 해당 항목이 한 번만 등장하며 결과가 `Good`이어야 합니다. 아래 테스트로 동일 시각 중복, 승인 불가, 승인 후 재발을 확인합니다.

```sh
python -m pytest -q -W error tests/test_findings.py -k 'recheck or recurrence or same_timestamp'
```

### 예제 C. FinOps 지표를 추가할 때

[공통 집계](../CCE/finops.py)와 Rust 변환 코드를 함께 확인합니다. Collector가 출력하는 `cce-finops/1`은 Rust의 입력이고, `cce-finops-report/1`은 분석 결과입니다. 비용은 통화 단위의 백만분의 일, 사용률은 0.01% 단위입니다. 누락값과 관측값 0을 구분하고 새 선택 필드가 없는 기존 입력도 테스트합니다.

ECS 서비스 사용률과 연결 계정 단위 Savings Plans 수치를 구분합니다. Cloud Run은 서비스, GKE는 네임스페이스 기준입니다. [합성 입력](../rust/demo/ecs.json)과 텍스트·HTML·JSON 출력을 함께 확인하세요. 실제 유료 API 호출 조건은 [FinOps 가이드](../FINOPS.md)에 있습니다.

## 4. DB와 배포 설정을 바꿀 때

- **스키마** — 모델과 [Alembic 리비전](../migrations/versions)을 함께 변경합니다. 직전 리비전을 `down_revision`으로 연결하고 빈 DB와 이전 버전 복사본에서 각각 `init_db.py`를 실행합니다. [초기화 코드](../CCE/schema.py)는 버전 정보가 없는 기존 테이블과 다른 조직에 연결된 DB를 거부합니다. 운영 데이터는 [백업 및 복원 절차](../BACKUP.md)를 따릅니다.
- **보고서** — 로컬 기본값은 `filesystem`입니다. AWS에서는 EFS를 기본으로 마운트하며 `report_bucket`을 지정하면 기존 S3 버킷을 사용합니다. S3에서 업로드·키 교체·보존 기간 정리와 백업 복원 시 객체 목록 불일치 및 ETag 충돌을 테스트합니다. 저장 방식 변경은 기존 파일을 이관하지 않습니다.
- **실행 환경** — [Terraform](../infra/aws)은 ECS Fargate 또는 EKS를 선택합니다. EKS 기본값은 관리형 노드 그룹이고 `eks.mode = "auto"`로 Auto Mode를 선택합니다. [Helm 차트](../infra/chart)는 EKS에 사용합니다. [로컬 인프라 검증](../infra/README.md#로컬-검증)에서 모의 계획과 렌더링 결과를 대조합니다. 실제 IAM·네트워크·마운트 검증은 별도 환경에서 진행합니다.

## 5. 제출 전 검증

Node.js로 브라우저 스크립트 문법을 검사합니다. Rust 변경 후에는 릴리스 실행 파일을 다시 빌드한 다음 전체 연동 테스트를 실행합니다.

```sh
ruff check .
ruff format --check .
node --check static/js/main.js
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo build --release --locked
TEST_CCE_OPS=1 python -m pytest -q -W error
git diff --check
git diff --cached --check
python scripts/check_git_data.py
```

DB 동작이 바뀌면 Docker를 기동한 뒤 아래 테스트를 각각 실행합니다. 테스트는 임시 컨테이너를 생성하며 최초 실행 시 이미지 다운로드가 필요할 수 있습니다.

```sh
python -m pytest -q -W error --postgres
python -m pytest -q -W error --mysql
python -m pytest -q -W error --mariadb
```

[Git 데이터 검사](../scripts/check_git_data.py)는 스테이징한 경로를 확인합니다. 제출 전 실제 diff에서도 키, 보고서 원문, 계정 식별자와 비용 자료가 포함되지 않았는지 확인하세요. 사용자 동작이 바뀌면 가이드와 변경 이력을 갱신합니다. [GitHub Actions](../.github/workflows/ci.yml)에서는 DB별 테스트, 컨테이너 기동과 인프라 검사를 실행합니다. 배포는 [설치 및 업그레이드](../DEPLOYMENT.md)에서 별도로 다룹니다.

| 증상 | 먼저 확인할 사항 |
|---|---|
| `/healthz`가 503 반환 | 실행 중인 앱의 DB 연결과 `alembic_version`이 코드의 현재 head와 일치하는지 확인합니다. |
| 로그인 후 API가 요청을 거부 | 갱신된 쿠키·CSRF 토큰, HTTPS의 동일 출처 Referer, 역할별 접근 범위를 확인합니다. |
| Rust 출력 파일 생성 실패 | `-o`는 새 파일만 생성합니다. 경로의 쓰기 권한과 기존 파일을 확인합니다. |
| 비용 합계 누락 | 청구 데이터의 날짜·통화·누락 일자를 확인합니다. 주간 비용은 일별 금액이 모두 있어야 계산됩니다. |
