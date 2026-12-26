# DB 선택과 오프라인 이전

한 설치에서 하나의 DB를 사용합니다. SQLite로 시작하려면 외부 DB 호스트와 Aurora 설정을 생략합니다. 웹, CLI, 알림 작업이 모두 같은 DB와 업로드 디렉터리, 키를 사용해야 합니다.

| DB | 선택 방법 | 테스트 환경 |
|---|---|---|
| SQLite | 기본값. `CCE_DATA_DIR/uploads.db` 사용 | 파일 및 메모리 |
| PostgreSQL | [CCE_PG_HOST 설정](DEPLOYMENT.md#외부-postgresql) | PostgreSQL 17 |
| MySQL | `CCE_MYSQL_HOST` 설정 | MySQL 8.4 |
| MariaDB | `CCE_MYSQL_HOST` 설정 | MariaDB 11.8 |
| Aurora PostgreSQL | [CCE_AURORA_ENGINE=postgresql](AURORA.md) | 로컬 PostgreSQL 호환성 및 설정 검사 |
| Aurora MySQL | [CCE_AURORA_ENGINE=mysql](AURORA.md) | 로컬 MySQL 호환성 및 설정 검사 |

외부 DB 종류를 동시에 설정하면 시작을 중단합니다. 서버 DB에서도 암호화된 원본 XML은 계속 `CCE_DATA_DIR/uploads`에 보관합니다.

## MySQL 또는 MariaDB 신규 설치

관리자가 엔진에 맞는 **한 줄만** 실행합니다. 계정 ID의 대소문자와 끝 공백을 구분하도록 정렬 규칙을 지정합니다. 다른 규칙이면 초기화가 중단됩니다.

```sql
-- MySQL 8.4 / MySQL 8.4 검증
CREATE DATABASE cce CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
-- MariaDB 11.8 / MariaDB 11.8 검증
CREATE DATABASE cce CHARACTER SET utf8mb4 COLLATE utf8mb4_nopad_bin;
```

전용 계정의 접속 출발지를 제한하고 서버에서 TLS를 요구하세요. 전용 DB 내에서 읽기·쓰기와 스키마 초기화 및 변경에 필요한 권한만 부여합니다. 초기화 작업에는 테이블과 인덱스 생성·변경, 외래 키 설정 권한이 필요합니다. 앱은 InnoDB, UTC, READ COMMITTED를 사용합니다.

[HTTPS 운영 설정](SECURITY.md)에 다음 변수를 추가하고 비밀번호는 1Password 참조로 주입합니다.

| 변수 | 설정 |
|---|---|
| `CCE_MYSQL_HOST` | 서버 인증서와 일치하는 호스트 이름 |
| `CCE_MYSQL_PORT`, `CCE_MYSQL_DATABASE`, `CCE_MYSQL_USER` | 기본값은 각각 3306, cce, cce |
| `CCE_MYSQL_PASSWORD` | 앱 전용 DB 암호 |
| `CCE_MYSQL_CA` | 사설 CA를 신뢰해야 할 때 PEM 파일의 절대 경로 |
| `CCE_MYSQL_SSLMODE` | 기본값 `verify-full`. `disable`은 격리된 로컬 테스트에만 사용 |

신규 설치는 [의존성 설치](README.md#시작하기) 후 같은 설정에서 `python init_db.py`를 실행하고 관리자 인증기를 등록합니다. 기존 데이터가 있으면 아래 이전 절차를 먼저 읽으세요.

### 외부 서버와 Docker Compose

[기본 Compose 설정](DEPLOYMENT.md#docker-compose로-새로-시작하기)에서 PostgreSQL 관련 변수를 빼고 위 MySQL 변수를 사용합니다. 사설 CA가 필요하면 `CCE_TLS_DIR`에 공개 CA 인증서 `db-ca.crt`를 추가하고 `CCE_MYSQL_CA=/run/tls/db-ca.crt`로 지정합니다. DB의 개인 키는 웹 컨테이너에 제공하지 않습니다.

```sh
runtime="$HOME/.config/cce-platform/compose.env"
export COMPOSE_FILE=compose.yaml:compose.mysql.yaml
op run --env-file "$runtime" -- docker compose config --services
op run --env-file "$runtime" -- docker compose build web
op run --env-file "$runtime" -- docker compose run --rm web python init_db.py
```

구성 출력에 `web`만 있는지 확인하세요. 이 설정은 DB 서버를 생성하지 않으며 TLS 검증을 항상 사용합니다. 같은 셸에서 기본 절차의 인증기 등록과 웹 기동을 진행합니다. 이후에도 이 설치를 관리할 때 두 Compose 파일을 함께 지정하세요.

## 기존 cce-platform DB 이전

[암호화 백업과 복원](BACKUP.md)으로 DB와 XML을 함께 보존할 수 있습니다. [Aurora 대상](AURORA.md)은 `aurora-check --target`을 먼저 실행합니다.

점검 시간에 백업 복사본으로 먼저 연습합니다. 이전 중에는 두 DB에 다른 프로세스가 쓰지 않도록 합니다. 버전 정보가 없는 원래 CCE DB는 지원하지 않습니다.

1. 웹과 모든 워커, 수집·알림·정리 및 키 교체 작업을 중지합니다. 원본 DB와 업로드 경로를 같은 시점에 백업하고 키와 기존 설정을 복구할 수 있는지 확인합니다. 원본은 [최신 스키마](DEPLOYMENT.md#기존-설치와-복구)여야 합니다.
2. 대상에 전용 빈 DB를 준비합니다. 대상에서 `init_db.py`를 먼저 실행하면 관리자 행이 생겨 복사가 거부됩니다. SQLite는 소유자 전용 디렉터리와 새 파일 경로를 준비합니다.
3. 원본 설정은 그대로 두고 별도 `target.env`에 대상 한 종류만 지정합니다. 서버 DB의 모든 연결 변수는 `CCE_`를 `CCE_TARGET_`으로 바꿉니다. 예를 들어 MySQL과 MariaDB는 `CCE_TARGET_MYSQL_HOST`, `CCE_TARGET_MYSQL_USER`, `CCE_TARGET_MYSQL_DATABASE`, `CCE_TARGET_MYSQL_PASSWORD`, 필요하면 `CCE_TARGET_MYSQL_CA`를 사용합니다. PostgreSQL은 `CCE_TARGET_PG_HOST` 등으로 설정합니다. SQLite는 `CCE_TARGET_SQLITE_PATH`에 새 데이터 디렉터리의 `uploads.db` 절대 경로를 지정합니다.
4. 아래 명령을 순서대로 하나씩 실행하고 출력과 종료 코드를 확인합니다. 첫 실행은 DB에 쓰지 않습니다. 원본의 스키마, 보고서 파일 목록, 암호문 복호화 가능 여부와 대상 상태를 검사합니다. 실제 삽입 시 길이 제한이나 DB 권한 문제로 실패할 수 있습니다.

```sh
config="$HOME/.config/cce-platform"
copy_cce_database() {
  op run --env-file "$config/production.env" --env-file "$config/target.env" -- \
    python -m flask --app app:create_app db-copy "$@"
}
copy_cce_database
# Run after verifying the backup and preflight checks
# 백업 및 사전 점검 확인 후 실행
copy_cce_database --apply
copy_cce_database --verify
```

`--apply`는 대상 스키마를 준비하고 한 트랜잭션에서 행을 복사합니다. 기본 키별로 열 값과 총 행 수를 대조한 후 커밋합니다. `--verify`는 다시 읽어 대조합니다. 계정과 MFA, SSO 연결, 보고서 상세 암호문, 조치 이력, 에이전트와 채널별 발송 기록을 유지합니다. 진행 중인 일회용 SSO 요청은 제외하며 건수를 `skipped_sso_tickets`로 출력합니다. 해당 사용자는 로그인을 다시 시작합니다.

**파일과 키는 별도로 유지합니다.** 원본 XML 파일은 자동으로 복사하지 않습니다. 경로 또는 호스트가 바뀌면 업로드 디렉터리를 안전하게 복사하고 원본과 대조하세요. 세션 서명 키, 보고서 키와 사용 중인 이전 키, MFA 키를 유지합니다. 검증 완료 후 운영 설정에 대상 DB를 일반 `CCE_` 변수로 지정하고 기존 DB 호스트 변수는 제거합니다. SQLite는 새 `CCE_DATA_DIR`를 사용합니다. 쓰기 재개 전 `/healthz`, MFA, SSO 연결, 보고서 상세와 조치 이력을 확인합니다.

### 실패와 복구

- 복사 도중 오류가 발생하면 데이터 트랜잭션을 롤백합니다. 빈 SQLite 파일, 스키마나 증가 번호가 남을 수 있습니다. 대상에 행이 있으면 재실행하지 말고 `--verify`로 상태를 확인하세요. 빈 최신 스키마에서는 재시도할 수 있습니다. 스키마 생성이 중단됐다면 새 전용 DB에서 재시도합니다.
- 원본은 전환이 끝날 때까지 보관합니다. 새 쓰기가 없으면 이전 연결 설정과 같은 시점의 업로드 경로·키로 복귀합니다. 쓰기를 재개했다면 먼저 양쪽을 보존하고 변경분을 대조합니다. 이 도구는 양방향 동기화나 변경분 병합을 수행하지 않습니다.

구현 참고 문서는 [SQLAlchemy MySQL·MariaDB 방언](https://docs.sqlalchemy.org/en/20/dialects/mysql.html), [PyMySQL 연결 설정](https://pymysql.readthedocs.io/en/latest/modules/connections.html), [InnoDB 잠금 읽기](https://dev.mysql.com/doc/refman/8.4/en/innodb-locking-reads.html)입니다.
