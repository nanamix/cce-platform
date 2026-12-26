# 정기 점검과 일일 알림

[최신 스키마 적용과 백업](DEPLOYMENT.md)을 먼저 확인하세요. 이 문서의 파일들은 저장소 밖에 두고 인증 정보는 `op://` 참조로만 관리합니다. 알림 발송과 주기 실행은 각각 활성화해야 합니다.

[신규 긴급 CVE 알림](PATCHES.md#신규-긴급-cve-알림), [NVD CVE 자동 갱신](CVE.md)과 [주기 백업](BACKUP.md)은 별도 프로세스에서 실행합니다.

## 1. 서버에 일정 등록

자산과 같은 플랫폼의 점검 기준을 만듭니다. 관리자 계정에서 [API](API.md)의 자산 및 기준 목록으로 ID를 확인합니다. 예시는 자산 12, 점검 기준 3, 점검 기한 24시간, 키 유효 기간 90일입니다.

1. 1Password에서 일정마다 서로 다른 32바이트 이상의 무작위 키를 준비합니다. 패딩 없는 URL-safe Base64 형식으로 43~128자입니다.
2. 서버의 등록 전용 `register.env`에는 해당 `CCE_AGENT_TOKEN` 참조를 둡니다. `production.env`에는 서버의 고정 `CCE_SECRET_KEY`와 기존 [운영 설정](SECURITY.md)을 유지합니다.
3. 서버 가상환경에서 아래 명령을 실행합니다. 서버는 키의 HMAC 검증값만 DB에 보관합니다.

```sh
config="$HOME/.config/cce-platform"
op run --env-file "$config/production.env" --env-file "$config/register.env" -- python -m flask --app app:create_app agent-register 12 3 --hours 24 --days 90
```

등록 즉시 첫 점검 대기 상태가 됩니다. 점검 기한은 최초 등록 또는 마지막으로 접수한 실제 점검 시각부터 계산합니다. 기한을 넘기면 **정기 점검·알림**에 점검 지연으로 표시됩니다. 수동 업로드와 키 교체는 기한을 초기화하지 않습니다.

- 교체 시 새 키를 준비한 뒤 등록 명령에 `--replace`를 추가합니다. 기존 키는 즉시 무효가 됩니다. 주기와 만료 일수도 다시 지정하세요.
- 해제 시 서버에서 `op run --env-file "$config/production.env" -- python -m flask --app app:create_app agent-revoke 12 3`을 실행합니다. 제출 이력은 남습니다.
- Docker에서는 `production.env` 대신 `compose.env`를 사용하고 등록 명령의 `python` 앞에 `docker compose run --rm -e CCE_AGENT_TOKEN web`을 붙입니다. 해제에는 `docker compose run --rm web`만 필요합니다. 일반 웹 컨테이너에 제출 키를 상시 주입하지 마세요.

## 2. Rust 에이전트로 서버별 XML 제출

Unix 계열 호스트에서는 [CCE Ops](CCE-OPS.md)의 `cce-ops` 실행 파일 하나로 XML을 확인하고 제출합니다. [릴리스](https://github.com/nanamix/cce-platform/releases)에서 호스트에 맞는 버전을 설치해 `PATH`에 추가하거나, 저장소에서 `cargo build --release --locked`로 빌드한 `target/release/cce-ops`를 사용하세요. 점검 도구는 기존 승인 절차에 따라 실행합니다. 에이전트는 전용 디렉터리에서 작성이 끝난 결과만 읽습니다.

- `agent.env`에는 스킴과 호스트·포트만 포함한 `CCE_AGENT_SERVER`와 해당 일정의 `CCE_AGENT_TOKEN` 참조를 둡니다. 서버 DB 암호, 웹 세션 키, 사용자 비밀번호는 필요하지 않습니다.
- 기본 Compose 주소는 같은 호스트에서만 접근할 수 있는 `https://localhost:8443`입니다. 다른 호스트는 승인된 HTTPS 경로와 신뢰할 수 있는 인증서가 필요합니다. 사설 CA를 쓰면 `SSL_CERT_FILE`로 PEM 형식 CA 파일 경로를 지정합니다. HTTP 리디렉션을 따르지 않으며 프록시를 거치지 않습니다.
- 점검이 끝난 시각을 UTC로 변환해 `YYYYMMDDTHHMMSSZ.xml` 형식으로 저장합니다. 임시 파일을 완성한 뒤 이름을 변경하세요. 링크와 5 MiB 초과 파일은 거부됩니다. 디렉터리에는 해당 자산·기준의 파일만 두고 쓰기 권한을 제한하세요.

```sh
cce-ops agent /var/lib/cce-inbox
op run --env-file "$HOME/.config/cce-platform/agent.env" -- cce-ops agent /var/lib/cce-inbox --send --watch 15
```

첫 명령은 네트워크 연결 없이 파일명·시각·크기와 파일 상태를 확인하고 로컬 후보 수를 표시합니다. XML 구조와 자산 일치는 서버에서 검증합니다. `--send`를 지정한 경우에만 서버 일정을 조회하고 일정 등록 시각 이상이면서 마지막 접수 시각보다 늦은 파일을 시간순으로 보냅니다. 미래 시각의 파일은 건너뜁니다.

두 번째 명령은 즉시 실행 후 15분 간격으로 반복합니다. `--watch`는 1~1,440분이며 생략하면 한 번만 실행합니다. 파일 처리나 서버 요청이 실패하면 해당 회차를 중단하고 다음 주기에 일정을 다시 조회합니다. 이미 접수한 시각의 파일은 수정해도 덮어쓰지 않습니다. 원본은 자동 삭제하지 않으므로 별도 보존 정책을 적용하세요.

기존 예약 작업의 `python3 scripts/agent.py`는 호환용으로 유지됩니다. 같은 인수를 Rust 실행 파일에 전달합니다. `CCE_OPS_BIN`에 신뢰하는 실행 파일의 절대 경로를 지정하거나 `PATH`에서 `cce-ops`를 찾을 수 있도록 설정하세요. 새 작업에는 `cce-ops agent`를 직접 사용하면 Python이 필요 없습니다.

## 3. 알림 채널 선택

알림은 한국 날짜 기준 오늘 기한, 기한 초과, [SLA](MONTHLY.md) 오늘 마감과 초과, 전일 재발, 패치 예외 만료, 점검 지연, 에이전트 키 만료 건수를 담습니다. 유효한 예외와 완료 건은 기한 집계에서 제외합니다. 모든 건수가 0이면 보내지 않습니다. 수신처, 웹훅과 SMTP 설정은 전송 전용 `notify.env`에 둡니다.

| 채널 옵션 | 환경 변수와 요청 형식 |
|---|---|
| `--channel slack` | `CCE_SLACK_WEBHOOK`에 [Slack Incoming Webhook](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/) 지정. hooks.slack.com의 /services/ 경로에 text 전송 |
| `--channel discord` | `CCE_DISCORD_WEBHOOK`에 [Discord Webhook](https://docs.discord.com/developers/resources/webhook) 지정. discord.com의 /api/webhooks/ 경로에 멘션을 비활성화한 content 전송 |
| `--channel teams` | `CCE_TEAMS_WEBHOOK`에 [Teams Workflows](https://learn.microsoft.com/en-us/connectors/teams/)의 웹훅 트리거 URL 지정. *.environment.api.powerplatform.com의 /workflows/ 포함 경로에 Adaptive Card 전송. 별도 OAuth 인증이 필요한 트리거는 지원하지 않음 |
| `--channel email` | `CCE_MAIL_FROM`, `CCE_MAIL_TO`에 주소를 각각 하나씩 지정. `CCE_SMTP_HOST`, `CCE_SMTP_USER`, `CCE_SMTP_PASSWORD` 필요. `CCE_SMTP_MODE`는 기본 tls(465) 또는 starttls(587). 별도 포트는 `CCE_SMTP_PORT`로 설정 |

아래 첫 명령은 미리보기입니다. 두 번째 명령은 승인된 수신처를 확인한 후 실행하세요. 사용하지 않을 채널은 해당 옵션을 생략합니다.

```sh
config="$HOME/.config/cce-platform"
op run --env-file "$config/production.env" -- python -m flask --app app:create_app notify
op run --env-file "$config/production.env" --env-file "$config/notify.env" -- python -m flask --app app:create_app notify --send --channel slack --channel discord --channel teams --channel email
```

Compose에서는 실행 중인 웹 컨테이너에 `docker compose exec -T`와 필요한 변수 이름을 `-e`로 각각 전달할 수 있습니다. 예를 들어 Slack만 보내는 경우 아래처럼 실행합니다.

```sh
op run --env-file "$config/compose.env" --env-file "$config/notify.env" -- docker compose exec -T -e CCE_SLACK_WEBHOOK web python -m flask --app app:create_app notify --send --channel slack
```

## 4. 예약과 재시도

운영자가 승인한 예약 도구에 발송 명령을 등록하세요. 예를 들어 서버 시간대가 Asia/Seoul인 cron에서 `0,15,30 9 * * *`로 매일 09시, 09시 15분, 09시 30분에 실행합니다. 가상환경, 작업 디렉터리와 1Password 접근을 예약 계정으로 먼저 확인하세요. 저장소 설치는 예약 작업을 등록하지 않습니다.

- 하루에 채널별로 한 번 접수되면 이후 실행에서 건너뜁니다. 일부 채널 실패 시 다른 채널도 처리하고 종료 코드 1을 반환합니다.
- 실패 또는 미완료 시 10분 이상 지난 다음 실행에서 재시도하며 채널당 하루 최대 3회 시도합니다. 재시도할 때는 최신 건수를 사용합니다.
- 전송 접수는 최종 수신 확인을 보장하지 않습니다. 상대가 접수한 직후 연결이 끊기면 재시도 과정에서 중복될 수 있습니다. **정기 점검·알림**에서 최근 12건의 상태를 확인하세요.
