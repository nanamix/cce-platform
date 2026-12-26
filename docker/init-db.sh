#!/bin/sh
# Only the bootstrap container receives the PostgreSQL administrator credential.
# 초기화 컨테이너에만 PostgreSQL 관리자 자격증명을 제공한다.
(
  set -eu
  : "${CCE_PG_PASSWORD:?missing application database credential}"
  psql --username postgres --dbname cce --set ON_ERROR_STOP=1 <<'SQL'
\getenv app_pass CCE_PG_PASSWORD
CREATE ROLE cce LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_pass';
GRANT CONNECT ON DATABASE cce TO cce;
GRANT USAGE, CREATE ON SCHEMA public TO cce;
SQL
)
