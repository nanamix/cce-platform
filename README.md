# CCE Platform

[![CCE checks](https://github.com/nanamix/cce-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/nanamix/cce-platform/actions/workflows/ci.yml)

서버·컨테이너·DB 점검 XML을 등록하고 기준 버전별 결과와 자산 이력을 조회하는 Flask 애플리케이션입니다. 수집 스크립트를 실행하거나 실제 시스템을 검사하는 기능은 포함하지 않습니다.

## 시작하기

Python 3.11 이상과 SQLite가 필요합니다. 기존 CCE와 분리된 새 데이터 경로를 사용합니다.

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

## 점검 흐름

1. 관리자가 **자산 관리**에서 플랫폼, IP와 선택 사항인 호스트 이름을 입력합니다.
2. **점검 기준 관리**에서 플랫폼·기준명·버전을 등록합니다. 기준이 변경되면 새 버전을 추가합니다.
3. 사용자가 **XML 업로드**에서 플랫폼과 해당하는 버전을 선택합니다. 기준 버전은 사용자 지정 분류이며, 실제 준수 여부를 자동 인증하지 않습니다.
4. **이력 검색**에서 상세 결과를 확인합니다. 같은 플랫폼에서 식별 정보가 일치하고 후보가 하나면 자동 연결합니다. 중복·불일치·미연결 건은 관리자가 직접 검토하고 연결하거나 해제합니다.
5. 관리자는 자산 목록의 **점검 이력**에서 연결된 보고서를 봅니다. 연결된 자산은 보고서 연결을 해제한 후 식별자를 수정하거나 삭제할 수 있습니다.

일반 사용자와 부서장은 본인 보고서만 조회·내보내기 할 수 있습니다. 관리자는 모든 보고서와 공용 자산, 사용자 및 기준을 관리합니다. CSV는 서버에서 권한을 재확인하고 내보내기 요청을 감사 기록에 남깁니다.

지원 형식은 Linux, Windows, Nginx, Apache, MariaDB, Docker, Kubernetes 마스터·워커입니다. 원본 XML은 암호화하고 설명·상세 데이터는 민감정보 패턴을 가린 후 암호화합니다. IP, 호스트 이름, 점검 결과 등의 검색·분류 정보는 DB에서 평문으로 사용합니다.

## 검증

```sh
python -m pip install -r requirements-dev.txt -r requirements-prod.txt
python -m pip check
python -m pytest -q -W error
ruff check .
ruff format --check .
node --check static/js/main.js
python scripts/check_git_data.py
python scripts/check_git_data.py --history
```

운영용 Gunicorn은 Unix 계열 환경을 사용합니다. 테스트는 임시 DB, 임시 키와 합성 데이터를 사용합니다. GitHub Actions는 테스트와 정적 검사를 실행하며 서비스를 배포하지 않습니다.

## 출처와 운영

[기존 CCE 프로젝트](https://github.com/leeyj/CCE)와 [nanamix/CCE의 보안 개선 버전](https://github.com/nanamix/CCE/commit/42bba70bcd52bfca42ed6f73460d66025fd27f15)을 기반으로 독립적인 Git 이력에서 개발합니다. 기존 점검 자료, DB, 점검 스크립트 ZIP과 과거 커밋은 포함하지 않습니다.

운영 설정과 복구 절차는 [보안 운영 안내](SECURITY.md)를 참고하세요.
