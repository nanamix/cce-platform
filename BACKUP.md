# 암호화 백업과 복원

웹과 분리된 CLI가 DB와 암호화된 원본 XML을 단일 `.ccebak` 파일로 백업합니다. 단일 실행이 기본입니다. 주기 실행은 명시적으로 시작해야 합니다. 서버에 일정이나 외부 전송, 자동 삭제를 등록하지 않습니다.

## 준비

- 최신 스키마에서 사용합니다. 앱과 같은 DB, `CCE_DATA_DIR`, 고정 세션 서명 키, 보고서 키, 사용 중인 이전 키와 MFA 키가 필요합니다. 백업에는 환경 설정과 키가 들어가지 않습니다. 백업 시점의 코드와 키를 별도로 복구할 수 있게 관리하세요.
- 백업 전용 `CCE_BACKUP_KEY`는 무작위 32바이트를 패딩 포함 URL-safe Base64로 인코딩한 값입니다. 다른 키와 분리하고 저장소 밖의 `backup.env`에 1Password 참조만 둡니다. 웹에는 이 키가 필요 없습니다.
- 서비스 계정 전용 백업 디렉터리와 복원 상위 디렉터리를 미리 만듭니다. 절대 경로, 권한 0700, 하드 링크가 가능한 파일시스템이 필요합니다. 업로드 폴더 밖에 두세요. 백업 파일은 권한 0600으로 만듭니다.
- 임시 SQLite와 암호화 전 아카이브에는 계정 해시와 자산 정보가 포함됩니다. 접근이 제한된 암호화 디스크 또는 충분한 전용 임시 공간을 사용하세요. 임시 파일이 동시에 여러 개 생길 수 있으므로 `TMPDIR`와 복원 상위 경로의 용량을 확인합니다. 강제 종료 후 잔여 파일도 점검합니다.

## 실행

```sh
config="$HOME/.config/cce-platform"
backup_dir="$HOME/.local/share/cce-backups"
restore_dir="$HOME/.local/share/cce-recovery"
mkdir -m 700 -p "$backup_dir" "$restore_dir"
cce_backup_cli() {
  op run --env-file "$config/production.env" --env-file "$config/backup.env" -- \
    python -m flask --app app:create_app "$@"
}
cce_backup_cli backup "$backup_dir"
```

DB 스냅샷의 행과 원본 파일 목록을 확인하고 XML과 암호화된 열, 등록된 MFA 정보를 복호화할 수 있는지 검사합니다. 동일한 XML 암호문과 SQLite 복사본을 AES-256-GCM으로 암호화합니다. 생성한 파일을 다시 열어 인증 태그, SQLite 무결성과 외래 키, 스키마 및 파일을 검증한 후에만 최종 이름으로 공개합니다. 진행 중인 일회용 SSO 요청은 제외합니다. 로그인은 다시 시작하면 됩니다.

동시 업로드로 파일 목록이 바뀌면 백업이 중단될 수 있습니다. 사용량이 낮은 시간에 실행하고 키 교체, 정리 및 마이그레이션과 겹치지 않게 합니다. 성공 시 `backup verified`와 행 수, XML 수, UTC 기준 파일명이 출력됩니다.

### 주기 실행

```sh
cce_backup_cli backup "$backup_dir" --every-hours 24
```

즉시 한 번 백업하고 완료 후 24시간마다 반복하는 포그라운드 프로세스입니다. 한 인스턴스만 실행하고 서비스 관리자로 종료 상태와 마지막 성공 시각을 감시하세요. 오류 시 0이 아닌 종료 코드로 중단합니다. 키 교체 후에는 새 설정으로 재시작하세요. 정해진 시각에 실행하려면 기존 스케줄러에서 단일 실행을 호출합니다. 백업 보존 기간, 별도 저장소 복제와 용량 경보는 운영자가 설정합니다.

Docker에서는 별도로 준비한 UID 10001 전용 디렉터리를 마운트합니다. 기본 컨테이너의 `/tmp`는 64 MiB이므로 아래 예시처럼 임시 공간을 별도로 지정합니다. 해당 설치의 Compose 파일 조합을 유지하세요.

```sh
op run --env-file "$config/compose.env" --env-file "$config/backup.env" -- \
  docker compose run --rm -T -e CCE_BACKUP_KEY -e TMPDIR=/work \
  -v "$backup_dir:/backup" -v "$restore_dir:/work" web \
  python -m flask --app app:create_app backup /backup
```

## 검증과 복원

실제 파일명을 사용합니다. 운영 DB가 없어도 검증과 복원은 가능합니다. 이 경우 위 함수의 `production.env`를 DB 호스트 변수 없이 별도 작업용 `CCE_DATA_DIR`와 원래 키만 담은 복구 설정으로 교체합니다. 복원할 경로는 아직 존재하지 않아야 합니다.

```sh
archive="$backup_dir/실제파일명.ccebak"
destination="$restore_dir/recovered"
cce_backup_cli backup-verify "$archive"
cce_backup_cli restore "$archive" "$destination"
# Run after reviewing the preview / 미리보기 결과를 확인한 후 실행
cce_backup_cli restore "$archive" "$destination" --apply
```

- `backup-verify`와 기본 `restore`는 임시 공간에서 검증한 후 정리합니다. `--apply`는 검증에 성공한 경우에만 새 경로에 `uploads.db`와 `uploads/`를 남깁니다. 기존 DB와 업로드 파일은 변경하지 않습니다.
- 복원은 백업을 만든 코드와 스키마 버전에서 먼저 실행합니다. 격리된 환경에서 `CCE_DATA_DIR`를 복원 경로로 지정하고 외부 DB 설정을 제거합니다. 서명 키와 암호화 키는 유지합니다. 발송과 수집을 중단한 상태에서 로그인과 MFA, 보고서 상세, 조치 이력을 확인합니다.
- PostgreSQL, MySQL, MariaDB와 [Aurora](AURORA.md)는 복원 디렉터리를 원본으로 설정하고 [db-copy 절차](DATABASE.md#기존-cce-platform-db-이전)로 새 전용 DB에 복사·검증한 뒤 연결을 전환합니다. 원본 XML은 복원된 디렉터리에서 계속 사용합니다.
- 복구 시점 뒤에 변경된 계정 권한, MFA 등록, 세션과 에이전트 키 폐기, 발송 이력은 별도로 대조해야 합니다. 전환 전 쓰기를 중지하고 현 상태를 보존합니다. 실패하면 기존 DB·파일·코드·키 조합으로 복귀합니다. 이 기능은 시점별 전체 백업이며 두 시점 사이의 변경분을 병합하지 않습니다.

## S3 보고서 복구

[S3 저장소](infra/README.md#보고서-저장소)를 사용하면 `backup`은 DB 파일 목록과 버킷의 현재 객체 목록을 비교하고 각 암호문을 복호화해 검증합니다. 불일치가 있으면 백업을 중단합니다. 백업 파일 자체는 지정한 보안 디렉터리에 저장하므로 여유 공간과 영속성을 확인하세요. `backup-verify`와 `restore`는 백업 안의 파일을 독립적으로 검증합니다. `restore --apply`는 새 로컬 경로로만 복원합니다.

1. 격리된 환경에서 DB와 암호화 파일을 같은 백업으로 복원합니다. 원본 DB와 버킷은 보존합니다.
2. 새 DB에 데이터를 복사하고 복원된 `uploads/`의 암호문을 파일명 그대로 새 전용 버킷의 빈 `reports/`에 이관합니다. 객체 목록에는 폴더 표시용 객체를 만들지 않습니다.
3. 새 환경에서 `rotate-reports`를 적용 옵션 없이 실행해 목록 및 복호화를 검증하고, 새 백업의 `backup-verify`가 성공하면 트래픽을 전환합니다. 실패 시 새 환경의 쓰기를 멈추고 기존 구성으로 돌아갑니다.

`retention --apply`는 삭제 대상 객체의 ETag를 확인하고 DB 커밋 후 객체를 삭제합니다. 삭제 실패 시 명령이 실패 건수를 반환합니다. DB와 현재 객체 목록을 대조하고, 누락된 DB 행과 백업을 확인한 뒤 남은 객체를 별도로 정리하세요. 버전 관리 버킷의 삭제 마커와 이전 버전은 별도의 수명 주기 정책을 적용합니다. 이전 버전과 백업의 복구 기한이 끝날 때까지 해당 암호화 키를 보관하세요.
