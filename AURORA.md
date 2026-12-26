# Amazon Aurora 연결과 전환

리전별 Aurora PostgreSQL 및 Aurora MySQL의 [클러스터 Writer 엔드포인트](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/Aurora.Endpoints.Cluster.html)를 사용합니다. 앱의 감사 기록과 로그인, 초기화에는 쓰기가 필요합니다. 이 설정은 직접 접속과 DB 비밀번호 인증을 지원합니다. Aurora DSQL, RDS Proxy, IAM 토큰 발급과 Reader 분리는 지원 범위에 포함되지 않습니다.

## 준비

1. 애플리케이션에서 접근할 수 있는 네트워크에 전용 DB와 앱 계정을 준비합니다. DB 접근은 필요한 출발지와 포트로 제한합니다. 스키마 생성 및 변경에 필요한 권한과 일상적인 읽기·쓰기 권한을 구분합니다. Aurora MySQL은 [MySQL 초기화 절차](DATABASE.md)에 따라 `utf8mb4_0900_bin`으로 생성합니다.
2. AWS에서 해당 리전에 맞는 [RDS CA 번들](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/UsingWithRDS.SSL.html)을 준비합니다. 서버 인증서와 호스트 이름을 모두 검증합니다. [PostgreSQL TLS](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/AuroraPostgreSQL.Security.html)와 [MySQL TLS](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/AuroraMySQL.Security.html) 문서도 확인하세요.
3. [운영 설정](SECURITY.md)에 아래 변수를 추가합니다. `CCE_PG_HOST`와 `CCE_MYSQL_HOST`는 제거합니다. 인증 정보는 저장소 밖의 1Password 참조로만 관리합니다.

| 변수 | 설정 |
|---|---|
| `CCE_AURORA_ENGINE` | `postgresql` 또는 `mysql`. AWS 엔진명 `aurora-postgresql`, `aurora-mysql`도 허용 |
| `CCE_AURORA_HOST` | 리전 Writer 이름. 예시 형식은 `demo.cluster-abcdefghijkl.ap-northeast-2.rds.amazonaws.com` |
| `CCE_AURORA_PORT` | 기본값은 PostgreSQL 5432, MySQL 3306 |
| `CCE_AURORA_DATABASE`, `CCE_AURORA_USER` | 기본값은 각각 `cce` |
| `CCE_AURORA_PASSWORD` | 전용 계정 암호 참조 |
| `CCE_AURORA_CA` | RDS CA 번들의 절대 경로 |
| `CCE_AURORA_SSLMODE` | `verify-full`만 허용 |

## 연결 점검

```sh
config="$HOME/.config/cce-platform"
op run --env-file "$config/production.env" -- python -m flask --app app:create_app aurora-check
```

연결 풀에서 꺼낼 때마다 PostgreSQL의 `transaction_read_only` 또는 MySQL의 `@@innodb_read_only`를 확인하고 읽기 전용 연결은 폐기합니다. 점검 명령은 현재 세션의 TLS, MySQL 정렬 규칙과 [Aurora PostgreSQL](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/aurora_version.html) 또는 [Aurora MySQL](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/AuroraMySQL.Updates.Versions.html)의 `aurora_version()` 응답을 검사합니다. 성공 시 엔진과 버전, `writer=ok tls=ok`를 표시합니다. 이 명령은 DB를 변경하지 않으며 계정의 실제 DDL·DML 권한은 별도로 확인해야 합니다.

- **신규 설치**는 점검 성공 후 [설치 절차](DEPLOYMENT.md)의 `python init_db.py`와 인증기 등록을 실행합니다.
- **기존 데이터 이전**은 원본 설정을 유지하고 대상 변수 전체에 `CCE_TARGET_AURORA_` 접두사를 사용합니다. 아래 점검 후 [db-copy 절차](DATABASE.md#기존-cce-platform-db-이전)를 진행합니다. 대상에 미리 관리자를 생성하지 마세요.

```sh
op run --env-file "$config/production.env" --env-file "$config/target.env" -- python -m flask --app app:create_app aurora-check --target
```

- **Docker Compose**는 [기본 구성](DEPLOYMENT.md#docker-compose로-새로-시작하기)의 PostgreSQL 변수를 제거하고 Aurora 변수를 추가합니다. `CCE_TLS_DIR`에 공개 CA 번들 `rds-ca.pem`을 둡니다. 웹은 `/run/tls/rds-ca.pem`을 읽습니다. 아래 셸 설정을 후속 관리 명령에도 유지하세요.

```sh
export COMPOSE_FILE=compose.yaml:compose.aurora.yaml
runtime="$HOME/.config/cce-platform/compose.env"
op run --env-file "$runtime" -- docker compose config --services
op run --env-file "$runtime" -- docker compose build web
op run --env-file "$runtime" -- docker compose run --rm web python -m flask --app app:create_app aurora-check
```

서비스 목록에 `web`만 표시되어야 합니다. 이 구성은 AWS 리소스를 만들지 않습니다.

## 운영 확인

- 장애 조치 직후에는 진행 중인 요청이 실패할 수 있습니다. 연결 확인과 최대 300초 풀 재사용 설정을 적용합니다. 커밋 여부가 불분명한 쓰기를 자동 재실행하지 않습니다. `aurora-check`, `/healthz`와 저장 결과를 확인한 뒤 필요한 작업만 재시도합니다.
- 원본 보고서 XML은 별도 파일로 남습니다. [앱 백업과 복원](BACKUP.md)을 사용해 DB와 파일을 함께 보존합니다. 전환 전 별도 환경에서 로그인, 업로드, 상세 조회, 백업 복원 및 장애 조치를 검증하세요.
- 저장소 테스트는 로컬 호환 엔진과 모의 연결을 사용합니다. 실제 AWS 버전과 권한, 장애 조치 검증은 대상 환경에서 수행합니다.
