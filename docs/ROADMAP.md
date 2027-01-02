# 0.3.0 운영 가이드

[저장소 운영 가이드](REPOSITORIES.md)에 따라 조직별 설정과 실제 운영 자료는 비공개 배포 저장소에서 관리하세요.

## P0 자산 정보와 배포 이미지

- 서버에서 `CCE_SERVER_PROFILE=managed`를 사용하면 관리자(9)와 자산 편집자(5) 외 역할에는 주요 화면에서 IP·호스트명과 보고서 상세 정보를 숨기고 CSV·PDF·XLSX 내보내기를 제한합니다. 도입 전 각 역할로 목록, 검색, 상세 화면과 다운로드를 확인하세요. 스키마 0015부터 자산·보고서의 구조화된 IP와 호스트명은 보고서 키로 암호화하며 `rotate-reports`로 키를 교체합니다. 자유 입력 메모에는 자동 비식별화가 적용되지 않습니다. 권한이 있는 사용자의 검색과 자산 매칭은 후보를 복호화하므로 대규모 환경에서는 복사본으로 처리 시간을 측정하세요. [기존 설치 업그레이드](../DEPLOYMENT.md)를 먼저 확인하세요.
- Docker와 Trivy를 설치한 빌드 환경에서 `sh scripts/scan_image.sh cce-platform:local`로 이미 빌드한 서버 이미지를 검사합니다. 기본 출력은 `target/security/sbom.cdx.json`과 `target/security/vulnerabilities.json`입니다. Flask나 Gunicorn이 목록에 없거나 수정 버전이 있는 HIGH·CRITICAL 취약점이 발견되면 실패합니다. 수정 버전이 없는 항목은 이 판정에서 제외됩니다.

## P1 서버 연동

초기화한 서버 DB와 조직 설정을 확인하고 `requirements-aws.txt`를 설치하세요. 읽기 전용 AWS 세션에서 아래 예시 값을 실제 대상에 맞춰 바꿉니다.

```sh
python -m flask --app app:create_app sync-ec2 --account 123456789012 --region ap-northeast-2 --vpc vpc-0123456789abcdef0
python -m flask --app app:create_app notify --channel slack --include-jira
```

- 첫 명령은 미리보기에서도 STS와 EC2를 조회합니다. 지정 VPC에서 실행 중이고 `CCEInventory=enabled`, `CCEPlatform=linux` 또는 `windows`로 분류된 인스턴스를 대상으로 합니다. 건수를 검토한 뒤 같은 명령에 `--apply`를 붙이면 다시 조회해 신규 자산만 추가합니다. 충돌 항목은 건너뜁니다. 기존 자산 갱신·삭제는 지원하지 않습니다.
- 두 번째 명령은 Jira 이슈 전송 상태를 포함한 Slack 알림을 미리 봅니다. 채널 설정과 발송 승인을 확인한 후 `--send`를 붙입니다. 채널별 일일 중복 방지가 적용됩니다. Jira 이슈 생성은 기존 `patch-issue` 절차를 사용합니다.
- SSO 공급자별 환경 변수 `CCE_SSO_<PROVIDER>_ALLOWED_ROLES`에 허용할 기존 역할 번호를 쉼표로 구분해 지정합니다. 예를 들어 `1,3,5`로 설정하면 7과 9는 해당 공급자를 통한 로그인이 제한됩니다. 미설정 시 기존 동작을 유지합니다. 로컬 로그인에는 적용되지 않으며 IdP 그룹에 따라 역할을 부여하지 않습니다.

### 그룹 기반 로그인 제한

OIDC, Microsoft, Cognito에서 공급자별 `CCE_SSO_<PROVIDER>_GROUP_ROLES`를 JSON 객체로 지정할 수 있습니다. 예를 들어 `{"staff":1,"inventory":5}`는 검증된 ID 토큰의 `groups` 배열(Cognito는 `cognito:groups`)을 역할 번호로 변환합니다. 실제 토큰에 들어가는 그룹 ID를 사용하세요. 매핑된 역할이 정확히 하나이며 기존 CCE 역할과 일치할 때만 연결·로그인을 허용합니다. 관리자(9)는 매핑할 수 없습니다. 계정의 역할을 자동 변경하지 않습니다. 그룹 변경은 다음 로그인 때 확인하며 매핑 설정이 변경되면 기존 SSO 세션도 무효화됩니다.

### Linux 정기 실행

[서비스 템플릿](../infra/systemd/cce-inventory.service.in)와 [타이머](../infra/systemd/cce-inventory.timer)는 단일 조직 서버에서 매시간 미리보기를 수행하는 예시입니다. Linux에 복사할 때 서비스 파일 이름은 `cce-inventory.service`로 지정하고 타이머 파일은 그대로 사용하세요. 실행 계정은 `cce`, 소스 경로는 `/opt/cce`입니다. `/etc/cce/inventory.conf`에 INVENTORY_ACCOUNT, INVENTORY_REGION, INVENTORY_VPC와 비밀이 아닌 서버 설정을 지정하세요. 서버 키와 DB 자격증명은 기존 비밀 주입 방식으로 서비스에 전달하고 AWS 접근은 인스턴스 역할로 제한하세요. 서비스에서 단독 실행을 확인한 뒤 타이머를 켭니다. 자동 등록이 승인된 경우에만 비공개 배포 저장소의 서비스 ExecStart 끝에 `--apply`를 추가하세요. 중단 시 타이머를 끄고 실행 중인 서비스도 확인하세요. 등록한 자산은 자동으로 삭제되지 않습니다.

## P2 데스크톱 배포

- Desktop은 선택한 경우에만 시작 시와 실행 중 24시간마다 새 정식 버전을 확인합니다. 설치 파일 자동 다운로드는 별도 설정이며 SHA-256 검증 후 사용자 승인으로 시스템 설치 프로그램을 엽니다. [자동 업데이트 설정](DESKTOP.md#desktop-자동-업데이트-설정)을 참고하세요.
- macOS 서명 빌드에서는 키체인에 준비한 Developer ID Application과 Developer ID Installer 인증서 이름을 각각 `CCE_MAC_APPLICATION_ID`, `CCE_MAC_INSTALLER_ID`로 지정하고 공증용 키체인 프로필 이름을 `CCE_MAC_NOTARY_PROFILE`로 지정한 뒤 `python scripts/package_desktop.py`를 실행합니다. 이 경로는 Apple에 패키지를 전송하므로 배포 승인을 받고 실행하세요. 일부 값만 지정하면 빌드가 중단됩니다.
- 세 값을 모두 생략하면 서명·공증을 거치지 않습니다. macOS에서 실행이 제한될 수 있습니다. 정식 배포 전 각 OS의 별도 사용자 계정에서 설치와 기존 데이터 재사용을 확인하세요.
