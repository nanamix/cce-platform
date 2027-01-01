# 설치와 업그레이드

기본 SQLite는 [로컬 시작하기](README.md#시작하기)와 [HTTPS 실행](SECURITY.md)을 참고하세요. 서버 DB는 PostgreSQL, MySQL, MariaDB 및 [Aurora PostgreSQL·MySQL](AURORA.md)을 지원합니다. [암호화 백업과 복원](BACKUP.md)도 확인하세요. [MySQL·MariaDB 설치와 DB 간 이전](DATABASE.md)에서 신규 설치와 기존 데이터 복사 절차를 구분해 확인하세요.

## 기존 설치와 복구

1. 쓰기와 워커를 중지합니다. DB와 업로드 경로를 같은 시점에 백업하고 기존 코드, 보고서 키와 MFA 키를 복구할 수 있는지 확인합니다.
2. 복사본에서 새 의존성을 설치하고 같은 환경 설정으로 `python init_db.py`를 실행합니다. 스키마 0015는 기존 자산과 보고서의 IP·호스트명을 현재 보고서 키로 암호화합니다. 서버와 예약 작업을 중지하고 백업 복사본에서 기존 키로 보고서가 열리는지 확인한 후 진행하세요. 대량 데이터 변환에는 추가 디스크와 시간이 필요합니다. 실패 시 이전 앱과 백업을 함께 복원하세요. 스키마 0014는 [조직·부서 소속과 감사 서명](OPERATORS.md)을 추가합니다. 기존 감사 기록은 미서명 상태로 남습니다. 스키마 0013은 패치 요청에 1차 승인자와 예외 만료일을 추가합니다. 기존 승인·적용·완료 상태는 유지합니다. 승인 대기 중인 P1부터 [이중 승인](PATCHES.md)이 필요하므로 운영 전 요청자 외에 관리자 두 명을 확보하세요. 스키마 0012는 [설치 제품, 확인한 영향 버전과 외부 이슈 연결](PRIORITY.md)을 위한 빈 테이블 3개를 추가합니다. 스키마 0011은 [SLA 정책과 월간 보안 보고서](MONTHLY.md)를 추가합니다. 완료되지 않은 항목의 기존 조치 기한을 초기 SLA 기한으로 복사합니다. 스키마 0010은 [패치 요청과 조치 이력, 채널별 긴급 CVE 알림](PATCHES.md)을 추가합니다. 스키마 0009는 [NVD CVE 목록과 동기화 시각](CVE.md)을 추가합니다. 스키마 0008은 SSO 연결과 일회용 인증 요청 테이블을 추가합니다. [SSO 설정](SSO.md)은 선택 사항입니다. 스키마 0007은 점검 일정, 채널별 알림 이력과 조치 이벤트 당시 위험도를 추가합니다. [자동 수집 및 알림](OPERATIONS.md)을 사용하기 전 업그레이드를 완료하세요. 스키마 0006은 기존 보고서의 통제 적용 여부를 거짓으로 초기화하고 점검 기준에 확정 시각을 추가합니다. 기존 관리자 계정은 유지합니다.
3. `/healthz`, MFA 로그인, 기존 보고서 조회, 새 XML 등록과 통제별 결과를 확인한 후 대상 환경에 같은 절차를 적용합니다.
4. 실패 시 워커를 중지하고 이전 코드와 같은 시점의 DB·업로드 경로, 해당 키를 복원합니다. 0013으로 내리면 테넌트 소속과 감사 서명이 삭제되므로 이전 백업으로 복구하세요. 0012로 내리면 1차 승인자와 예외 기한이 사라지고 구버전에서 새 패치 이벤트를 해석할 수 없습니다. 새 이벤트가 생겼다면 업그레이드 전 백업으로 복구하세요. 0011로 내리면 설치 제품, 영향 버전과 이슈 전송 기록이 사라집니다. 이미 발급된 외부 이슈는 유지되므로 재전송 전 중복 여부를 확인하세요. 0010으로 내리면 SLA 기한과 정책, 월간 집계가 사라집니다. 0009로 내리면 패치 요청·이력과 긴급 알림 기록이 삭제됩니다. 0008로 내리면 CVE 목록과 동기화 시각이 삭제됩니다. 0007로 내리면 SSO 연결과 진행 중인 인증 정보가 삭제됩니다. 0006으로 내리면 점검 일정·키 검증값·알림 이력·이벤트 위험도가 사라집니다. 0005로 내리면 통제 연결과 적용 정보가 사라집니다.

## AWS 배포

[Terraform과 Helm 운영 절차](infra/README.md)에서 ECS Fargate 또는 EKS의 사설 네트워크, RDS 초기화, 런타임 키 주입, 검증과 롤백 방법을 확인하세요.

## 외부 PostgreSQL

전용 DB와 로그인 역할을 준비합니다. 역할에는 연결 권한과 전용 스키마의 사용·테이블 생성 권한이 필요합니다. 마이그레이션과 앱은 같은 역할을 사용합니다. 여러 워커는 같은 DB와 파일 경로, 같은 키를 사용해야 합니다.

| 변수 | 설정 |
|---|---|
| `CCE_PG_HOST` | 설정하면 PostgreSQL 사용. `CCE_MYSQL_HOST`와 동시 지정 금지 |
| `CCE_PG_PORT`, `CCE_PG_DATABASE`, `CCE_PG_USER` | 기본값은 각각 5432, cce, cce |
| `CCE_PG_PASSWORD` | 앱 전용 DB 암호. 실행 시 주입 |
| `CCE_PG_SSLMODE` | 기본값 verify-full. 서버 이름과 신뢰할 CA를 준비하고 필요하면 `PGSSLROOTCERT`로 CA 경로 지정 |

[HTTPS 운영 설정](SECURITY.md)에 위 변수를 추가하고 같은 초기화와 인증기 등록 절차를 사용합니다. 보고서 파일은 계속 `CCE_DATA_DIR`에 보관합니다.

## Docker Compose로 새로 시작하기

단일 호스트에서 PostgreSQL 17과 HTTPS 웹을 실행합니다. DB는 호스트에 포트를 게시하지 않으며 Compose 내부망에서만 사용합니다. 이 내부 연결은 TLS를 사용하지 않습니다. 외부 DB의 기본 TLS 검증은 유지하세요. 웹은 UID 10001로 실행하며 호스트의 127.0.0.1에만 포트를 게시합니다.

저장소 밖의 `$HOME/.config/cce-platform/compose.env`에 아래 설정을 준비하세요. 인증 정보에는 1Password 참조만 넣습니다. Docker 관리 권한이 있으면 컨테이너 환경을 조회할 수 있으므로 접근을 제한하고 설정 검사는 `config --quiet`로 수행하세요.

- `POSTGRES_PASSWORD`와 `CCE_PG_PASSWORD`에 각각 DB 초기 관리자와 앱 역할의 서로 다른 암호를 지정합니다. 첫 DB 볼륨 초기화 때 적용되며 이후 환경 변수 교체만으로 DB 암호가 바뀌지 않습니다.
- `CCE_SECRET_KEY`, `CCE_REPORT_KEY`, `CCE_MFA_KEY`는 [보안 운영 안내](SECURITY.md)에 따라 서로 다른 키를 사용합니다.
- `CCE_HOST`의 기본값은 localhost, `CCE_PORT`는 8443입니다. `CCE_TLS_DIR`에 인증서 체인 `tls.crt`와 개인 키 `tls.key`만 담은 전용 디렉터리의 절대 경로를 지정합니다. 인증서는 호스트 이름과 일치해야 합니다. UID 10001이 읽을 수 있게 하고 개인 키는 공개하지 마세요.
- 별도 `enroll-admin.env`에는 관리자 인증기용 `CCE_MFA_ENROLL_SECRET` 참조만 둡니다. [등록 절차](SECURITY.md#인증기-등록과-계정-복구)에 따라 인증기를 미리 준비합니다.

```sh
runtime="$HOME/.config/cce-platform/compose.env"
enrollment="$HOME/.config/cce-platform/enroll-admin.env"
op run --env-file "$runtime" -- docker compose config --quiet
op run --env-file "$runtime" -- docker compose build web
op run --env-file "$runtime" -- docker compose up -d --wait db
op run --env-file "$runtime" -- docker compose run --rm web python init_db.py
op run --env-file "$runtime" --env-file "$enrollment" -- docker compose run --rm -e CCE_MFA_ENROLL_SECRET web python -m flask --app app:create_app enroll-mfa admin
op run --env-file "$runtime" -- docker compose up -d --wait web
op run --env-file "$runtime" -- docker compose ps
```

기본 접속 주소는 [https://localhost:8443/login](https://localhost:8443/login)입니다. 등록에 쓴 코드 다음 코드로 로그인하세요. `pgdata`와 `reports` 볼륨을 함께 백업하세요. 중지할 때는 같은 설정으로 `docker compose stop`을 사용합니다. 볼륨을 삭제하면 저장한 자료가 사라집니다.
