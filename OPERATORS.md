# 조직·부서별 운영과 감사

기존 설치는 [업그레이드 절차](DEPLOYMENT.md)에 따라 스키마 0014로 업그레이드합니다. 단일 설치는 기존 계정과 데이터를 유지합니다. 새 감사 서명과 지표 수집은 별도로 설정합니다.

## 조직·부서별 격리

한 테넌트는 한 조직의 한 부서입니다. 테넌트마다 별도 Flask 앱, 사용자·권한, DB, 보고서 경로, 키와 호스트 전용 세션을 사용합니다. 계정의 부서명은 표시용입니다. 여러 부서를 합산하는 계정은 없습니다. 같은 프로세스의 운영자는 모든 부서의 키에 접근할 수 있으므로 운영자까지 분리해야 하면 별도 배포와 OS 권한을 사용하세요.

1. 새 환경에서 `CCE_DATA_DIR`에 소유자 전용 절대 경로(0700)를 준비합니다. `CCE_TENANTS`는 예를 들어 `{"acme.ops":"ops.example.org","acme.dev":"dev.example.org"}`로 설정합니다. ID의 각 부분은 소문자로 시작하는 영소문자·숫자 1~21자입니다. 등록한 모든 호스트를 포함한 TLS 인증서를 준비합니다. 프록시에서 허용할 호스트를 제한하세요. 앱은 HTTP Host의 이름으로 선택하며 전달 헤더를 사용하지 않습니다.
2. `acme.ops`에는 `CCE_T_ACME_OPS_`, `acme.dev`에는 `CCE_T_ACME_DEV_` 접두사를 사용합니다. 각 접두사에 `SECRET_KEY`, `REPORT_KEY`, `MFA_KEY`, `AUDIT_KEY`를 붙여 모두 다른 키를 지정하세요. [키 형식 및 인증기 등록](SECURITY.md)을 따릅니다. 보고서·MFA는 32바이트의 URL 안전 Base64 Fernet 키입니다. 이전 보고서 키와 지표 토큰은 선택입니다. 키는 저장소 밖의 환경 파일에 1Password 참조로만 보관하세요.
3. 기본 SQLite는 `CCE_DATA_DIR/acme.ops/uploads.db`, 암호화 파일은 같은 부서의 `uploads/`에 둡니다. 외부 DB는 부서마다 빈 DB와 해당 DB 전용 계정을 준비하고 [PostgreSQL](DEPLOYMENT.md), [MySQL·MariaDB](DATABASE.md), [Aurora](AURORA.md)와 [SSO](SSO.md)의 `CCE_`를 부서 접두사로 교체하세요. 예를 들어 `CCE_T_ACME_OPS_PG_HOST`를 사용합니다. 단일 설치의 DB·SSO 변수를 함께 넣지 마세요. 기본 Compose 파일은 단일 설치용입니다.
4. 아래처럼 부서별로 초기화하고 관리자 인증기를 등록한 후 운영 팩토리를 실행합니다. 초기화는 빈 DB에만 소속을 기록합니다. 기존 단일 설치 DB를 자동 분할하거나 다른 부서에 귀속하지 않습니다. 이름을 변경하거나 바인딩을 직접 편집하지 마세요.

```sh
config="$HOME/.config/cce-platform"
for scope in acme.ops acme.dev; do
  CCE_TENANT_ID="$scope" op run --env-file "$config/tenants.env" -- python init_db.py || exit 1
  CCE_TENANT_ID="$scope" op run --env-file "$config/tenants.env" --env-file "$config/$scope-enroll.env" -- python -m flask --app app:create_app enroll-mfa admin || exit 1
done
op run --env-file "$config/tenants.env" -- gunicorn -c gunicorn.conf.py 'wsgi:production_app()'
```

각 호스트에서 `/healthz`, 로그인 화면의 소속과 권한별 검색을 확인합니다. 등록되지 않은 호스트는 404입니다. 잘못 연결된 DB가 하나라도 있으면 운영 팩토리 시작이 중단됩니다. 테넌트 수만큼 DB 연결 풀과 CVE 저장 용량이 늘어납니다.

CLI는 `CCE_TENANT_ID`를 지정해 한 부서씩 실행합니다. CVE 갱신, 알림, 외부 이슈, 에이전트, 백업과 복원 작업도 부서별로 실행하세요. CLI 전용 입력과 목적지 변수(메일, 웹훅, 백업 키, 이전 대상 등)는 기존 변수명으로 해당 부서 전용 프로세스에만 주입하세요. 웹 프로세스와 공유하지 마세요. 복구 시 같은 부서 ID와 키를 사용합니다. 원본 DB가 유실되었다면 격리 환경에 같은 ID로 빈 설치를 먼저 초기화하고 [백업 검증 및 복원](BACKUP.md)을 새 경로에서 수행합니다. 복구된 DB의 소속과 XML, 감사 검증 결과를 확인한 뒤 전환하세요.

## 통합 검색

로그인 후 통합 검색에서 최대 100자로 검색합니다. 결과는 분류별 10건까지 표시합니다. 검색어는 URL에 포함되므로 프록시의 쿼리 기록을 끄고 인증 정보를 입력하지 마세요.

- CVE 번호는 로그인 사용자에게 열려 있습니다. 점검 보고서의 호스트와 시스템은 본인 등록분, 조치 항목과 작업 코드는 본인 담당분을 검색합니다. 검토자와 관리자는 같은 부서 전체를 조회합니다.
- 자산의 호스트·IP·플랫폼과 SBOM에서 등록한 제품은 자산 담당자와 관리자만 검색합니다. 패치 이력은 자산 담당자 본인의 요청과 검토자·관리자 전체 조회 권한을 따릅니다. 암호화된 의견과 증거는 검색하지 않습니다.

## 감사 기록

단일 설치에서는 `CCE_AUDIT_KEY`를 설정하면 새 감사 행에 HMAC-SHA256을 기록합니다. 감사 키와 아래 지표 토큰은 각각 독립된 난수 32바이트를 URL 안전 Base64로 인코딩해 사용하세요. 감사 키는 복구할 수 있게 DB와 분리 보관합니다. 키를 바꾸면 이전 서명이 불일치로 표시됩니다.

관리자는 감사 로그에서 작업 코드와 HTTP 상태로 필터링하고 최대 5,000건을 CSV로 내려받을 수 있습니다. CSV에는 계정·접속지 지문과 검증 당시의 판정이 포함됩니다. 반출 파일을 제한된 경로에서 관리하세요.

```sh
op run --env-file "$HOME/.config/cce-platform/production.env" -- python -m flask --app app:create_app audit-verify
```

부서별 설치에서는 앞의 설정 파일과 부서 ID를 사용합니다. 검증 대상은 소속, 행 ID, 시각, 작업, 상태, 계정·출처 지문, 대상입니다. 키 누락, 불일치, 미서명이 있으면 명령이 실패합니다. 업그레이드 전 기록에는 소급 서명하지 않습니다. 행 삭제나 전체 DB 되돌리기, 키 유출까지 감지할 수 없으므로 별도 보존소와 백업을 운영하세요.

## Prometheus와 Grafana

`CCE_METRICS_TOKEN`을 설정하지 않으면 `/metrics`는 404입니다. 설정 후 HTTPS와 별도 Bearer 토큰이 필요합니다. 브라우저 세션으로는 허용하지 않습니다. 대상 호스트와 인증 파일을 부서마다 분리하고 수집 서버에서만 접근을 허용하세요.

1. [Prometheus 설정 예시](monitoring/prometheus.yml)의 대상과 인증 파일을 환경에 맞게 변경합니다. 서비스 계정만 읽는 파일로 토큰을 주입하고 TLS 검증을 유지하세요. [수집 설정](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)을 적용하기 전 `promtool check config`로 검사합니다.
2. Prometheus에서 대상의 `up`과 지표를 확인하고 [Grafana 대시보드](monitoring/grafana.json)를 가져와 Prometheus 데이터 소스를 선택합니다. 패널은 데이터 소스의 모든 대상에 대해 작업과 인스턴스를 표시합니다. 부서별 열람자를 제한하려면 데이터 소스와 접근 권한도 분리하세요.
3. 게이지 15개 중 첫 줄은 SLA 초과, 긴급 미완료, 긴급 알림 실패입니다. 1건부터 강조합니다. `cce_findings_overdue`는 조치 예정일 기준이며 `cce_findings_sla_overdue`는 SLA 기준입니다. 긴급 CVE 수는 로컬 목록 기준입니다. NVD 동기화 전 시각은 0이며 이후에는 Unix 초 단위입니다. 스키마 버전이 맞지 않으면 인증 후 503을 반환합니다.

같은 집계를 [CCE Ops](CCE-OPS.md)에서 분석할 수 있습니다. 응답 첫 줄의 주석에는 수집 시각과 비교용 범위 지문이 있습니다. 계정·자산·CVE 식별자를 넣지 않습니다. 관리자의 **운영 지표 다운로드**는 별도 세션 경로이며 감사 작업 코드는 `ops_export`입니다. 대시보드의 **긴급 알림 전송 실패**를 누르면 실패만 20건씩 조회합니다. 전체 알림 보기에서 일정과 일일 알림을 다시 볼 수 있습니다.
