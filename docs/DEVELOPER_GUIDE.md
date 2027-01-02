# CCE Platform 개발자 가이드

[프로젝트 홈](../README.md) · [사용자 가이드](USER_GUIDE.md) · [아키텍처](architecture/README.md) · [API v1](../API.md) · [변경 이력](../CHANGELOG.md)

처음 기여한다면 **합성 데이터로 테스트를 실행한 뒤**, 변경할 기능의 진입점과 검증 기준을 찾으세요. 웹 화면을 직접 확인할 때만 로컬 DB와 로그인 계정을 준비합니다. 아래 명령은 저장소 루트의 Bash 또는 zsh에서 실행합니다.

[저장소 운영 가이드](REPOSITORIES.md)에서 공통 코드와 배포 설정의 범위를 확인하세요. Desktop 빌드에는 Git 체크아웃이 필요하며 새 리소스는 Git에 추가한 뒤 빌드하세요.

## 설치형 앱 빌드와 검증

[설치 안내](DESKTOP.md)의 OS별 도구와 Python 3.12를 준비하세요. 서버 개발 환경과 분리된 가상환경을 사용합니다. 아래는 macOS와 Ubuntu 예시입니다.

```sh
python3.12 -m venv target/desktop-env
source target/desktop-env/bin/activate
python -m pip install -r requirements-desktop.txt
python desktop.py --smoke-test
python -m scripts.test_desktop_gui
python scripts/package_desktop.py
```

Windows PowerShell에서는 처음 두 줄을 다음 명령으로 바꾸세요. 나머지 네 줄은 같습니다.

```powershell
py -3.12 -m venv target/desktop-env
.\\target\\desktop-env\\Scripts\\Activate.ps1
```

| 변경 위치 | 확인할 동작 |
|---|---|
| `desktop.py` | 서버용 환경 변수 분리, 키 잠금 해제, SQLite 초기화 |
| `desktop_ui.py` | PySide6 설정 창, 중복 실행 방지, Waitress의 127.0.0.1 바인딩과 종료 |
| `scripts/package_desktop.py` | PyInstaller가 설정·템플릿·정적 파일·마이그레이션을 포함하는지 확인 |
| `scripts/desktop.iss` | Windows 사용자별 설치 경로와 시작 메뉴 바로가기 확인 |
| `.github/workflows/desktop.yml` | 수동 실행 또는 desktop-v 태그로 대상 OS별 설치 파일과 체크섬 생성 |

`python desktop.py`로 실제 창을 엽니다. `scripts.test_desktop_gui`는 임시 데이터로 잘못된 입력과 잠금 해제, 관리자 로그인, 첫 보고서 안내, 앱 종료를 검사합니다. 브라우저 실행은 모의 처리하고 실제 로컬 HTTP 요청을 보냅니다.

**검증 순서**는 소스 실행 → 번들 실행 → 설치 후 실사용입니다. 빌드 스크립트는 번들로 임시 DB를 두 번 열고 `/healthz`, `/login`, `/static/js/main.js`의 HTTP 200을 검사합니다. 소스만 통과하면 빌드 로그에서 누락된 모듈과 리소스 경로를 확인하세요.

최종 확인은 별도 OS 계정에서 `target/desktop/`의 설치 파일로 진행하세요. 관리자 생성, 합성 XML 등록, 종료 후 재실행, 기존 보고서 열기까지 확인합니다. 자동 검사 범위에 설치 마법사와 브라우저 조작은 포함되지 않습니다. 패키지 버전은 [scripts/desktop_release.py](../scripts/desktop_release.py)의 `VERSION`으로 결정되므로 태그와 맞춰 확인하세요. 서명과 공증 절차는 [로드맵 운영 가이드](ROADMAP.md)를 참고하세요.

## 1. 첫 빌드와 테스트

### Rust CLI와 Collector

`cce-ops` 하나로 운영·보안·비용 지표를 조회하고 보고서를 생성합니다. Rust 2024 에디션과 잠금 파일의 의존성을 지원하는 최신 안정 Rust 도구 모음, rustfmt, Clippy가 필요합니다. 최초 빌드에는 의존성 다운로드와 C/C++ 빌드 도구가 필요할 수 있습니다. 다음 명령은 합성 입력으로 실행하며 클라우드 자격증명이나 로컬 DB가 필요하지 않습니다.

```sh
cargo test --locked
cargo build --release --locked
export PATH="$PWD/target/release:$PATH"
cce-ops --demo
cce-ops --finops --demo --format json
cce-ops collect --help
cce-ops collect ops --input rust/demo/current.txt --format text
```

[진입점](../rust/main.rs)에서 `collect`를 선택하면 [Collector 모듈](../rust/collect/mod.rs)이 데이터 출처와 출력 형식을 결정합니다. `--demo`, `--finops` 및 파일 분석은 오프라인으로 동작합니다. [CCE Ops](../CCE-OPS.md)에서 macOS 앱 패키징과 운영 지표 조회 예제를 확인할 수 있습니다.

| Rust 명령 | 입력과 접근 범위 | 기본 출력 |
|---|---|---|
| `collect ops` | `CCE_METRICS_URL`과 `CCE_METRICS_TOKEN`으로 HTTPS 지표 조회. `--input`으로 파일 또는 표준 입력 `-` 선택 | CCE 운영 지표 스냅샷 |
| `collect ops --security-hub` | `CCE-OPS/1` 운영 지표에 AWS 통계 추가 | Security Hub 지표를 포함한 `CCE-OPS/2` |
| `collect security-hub` | 지정 계정과 리전의 미해결 탐지 통계 4개 | 통계 JSON |
| `collect ecs`, `collect cloud-run`, `collect gke` | 각 공급자의 인증 세션으로 사용률 조회. 비용은 [별도 옵션](../FINOPS.md#조회와-보고서-형식)으로 선택 | `cce-finops/1` JSON |
| `agent <inbox>` (Unix) | XML 제출 후보 확인. [제출 옵션](../OPERATIONS.md) `--send`로 전송 활성화 | 로컬 점검 결과 |

`collect ops --security-hub`로 생성한 스냅샷은 CCE 집계 시각을 유지하고 CCE 범위와 AWS 계정·리전을 함께 반영합니다. 두 시점을 비교할 때 같은 환경과 같은 경로에서 생성한 스냅샷을 선택하세요. `collect security-hub`의 통계 JSON만으로는 운영 지표 보고서를 생성할 수 없습니다.

### Python 웹 및 연동 테스트

Flask 웹 서비스와 Python 연동 테스트에는 Python 3.11 이상(CI는 3.12)을 사용합니다. [기존 Python FinOps 명령](../FINOPS.md#기존-python-실행-명령-이전)은 [호환 모듈](../CCE/finops.py)에서 `CCE_OPS_BIN`의 절대 경로나 `PATH`의 `cce-ops`로 실행을 넘깁니다. `TEST_CCE_OPS=1`로 연동 테스트를 실행하면 저장소의 `target/release/cce-ops`를 사용하므로 먼저 위 릴리스 빌드를 완료하세요.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt -r requirements-prod.txt
python -m pip check
python -m pytest -q -W error tests/test_findings.py tests/test_report_storage.py
TEST_CCE_OPS=1 python -m pytest -q -W error tests/test_ops.py tests/test_finops.py
```

[테스트 설정](../tests/conftest.py)은 각 테스트에서 기존 `CCE_*` 환경 변수를 제거합니다. 기본 DB는 임시 SQLite입니다. 보고서 저장소 테스트는 S3 응답을 모의 처리합니다.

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
| XML 제출·조회 | [에이전트](../rust/collect/agent.rs), [웹](../CCE/reports.py), [API](../CCE/api.py), [파서와 저장](../CCE/upload_processors.py), [자산 매칭](../CCE/inventory.py) | [운영 연동](../tests/test_operations.py), [웹](../tests/test_app.py), [API와 통제](../tests/test_api_controls.py) |
| 조치·재점검 | [요청과 권한](../CCE/findings.py), [상태 전이](../CCE/remediation.py), [상세 화면](../templates/finding_detail.html) | [조치 시나리오](../tests/test_findings.py) |
| DB와 암호화 파일 | [모델](../CCE/models.py), [암호화](../CCE/protection.py), [저장소](../CCE/report_storage.py) | [저장소](../tests/test_report_storage.py), [키 교체](../tests/test_rotation.py), [이관·복구](../tests/test_transfer.py) |
| 보안 운영 지표 | [서버 집계](../CCE/insights.py), [HTTPS 조회](../rust/collect/ops.rs), [Security Hub](../rust/collect/hub.rs), [Rust 입력](../rust/snapshot.rs), [판정](../rust/metrics.rs), [출력](../rust/report.rs) | [서버 지표](../tests/test_insights.py), [연동](../tests/test_ops.py) |
| 비용 분석 | [ECS](../rust/collect/ecs.rs), [Savings Plans](../rust/collect/cost.rs), [GCP](../rust/collect/gcp.rs), [Rust 분석](../rust/finops.rs) | [ECS 사용률](../rust/collect/ecs/tests.rs), [비용과 약정](../rust/collect/cost/tests.rs), [GCP 요청과 응답](../rust/collect/gcp/tests.rs), [보고서](../rust/tests.rs), [CLI 연동](../tests/test_finops.py) |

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

[공통 집계](../rust/collect/mod.rs)의 `summarize`와 [분석 코드](../rust/finops.rs)의 스냅샷 구조체를 함께 확인합니다. `collect`의 기본 출력 `cce-finops/1`은 `--finops`로 다시 읽을 수 있습니다. `--format json`으로 생성하는 `cce-finops-report/1`은 분석 결과입니다. 비용은 통화 단위의 백만분의 일, 사용률은 0.01% 단위입니다. 누락값과 관측값 0을 구분하고 새 선택 필드가 없는 기존 입력도 테스트합니다.

ECS 서비스 사용률과 연결 계정 단위 Savings Plans 수치를 구분합니다. Cloud Run은 서비스, GKE는 네임스페이스 기준입니다. [합성 입력](../rust/demo/ecs.json)과 텍스트·HTML·JSON 출력을 함께 확인하세요. 실제 유료 API 호출 조건은 [FinOps 가이드](../FINOPS.md)에 있습니다.

아래 예시로 공급자별 테스트와 기존 스냅샷 호환성을 확인합니다. 운영 응답에서 가져온 계정 ID, 리소스 이름이나 오류 본문이 보고서 또는 로그에 남지 않도록 합성 데이터로 검증합니다.

```sh
cargo test --locked collect::
cce-ops --finops rust/demo/ecs.json --format text
```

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

### 점검 ZIP 기준 변경

`CCE/downloads.py`의 `RELEASES`는 현재 허용할 파일과 기준 해시를 관리합니다. 승인본이 바뀌면 기존 `CATALOG` 기록을 보존하고 새 SHA-256에 해당하는 `CatalogEntry`를 추가합니다. 파일명, 등록일, 근거 리비전을 기록합니다. 원본 버전과 검토일은 증빙이 있을 때만 `version`, `reviewed`에 입력합니다. 공개 저장소에 ZIP이나 점검 결과를 추가하지 않습니다.

`tests/test_app.py`에서 허용 목록과 최종 이력 일치, 파일 상태 변경, XML 사전 검사와 저장 검증을 확인합니다. 사전 검사와 실제 등록은 `prepare_upload`와 `parse_report`를 공유합니다. CSV와 Excel은 `CCE/report_tables.py`에서 XML로 변환합니다. 양식, 검증 오류와 암호화 저장은 `tests/test_report_tables.py`에서 확인합니다.
