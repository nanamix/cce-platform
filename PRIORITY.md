# 자산별 패치 후보와 외부 이슈

[스키마 0014로 업그레이드](DEPLOYMENT.md)하고 [CVE 목록을 갱신](CVE.md)합니다. 새 테이블은 비어 있습니다. 자산 담당자와 관리자가 제품 정보를 등록한 뒤부터 조회할 때마다 후보를 계산합니다.

## 후보 확인과 승인

1. 자산 담당자 또는 관리자가 **자산 관리 → 설치 제품**에서 확인한 설치 버전을 입력합니다. 예를 들어 `example/widget@2.1.0`을 한 줄에 하나씩 최대 100개까지 입력할 수 있습니다. 기존 목록에 추가하며 중복은 한 번만 저장합니다.
2. 관리자가 **CVE 정보 → 영향 버전**에서 공급사 공지를 확인한 후 같은 형식으로 해당 버전을 등록합니다. 공지에 범위만 있다면 포함 여부를 검토한 구체적인 버전만 입력하세요.
3. **보안 패치 → 자산별 패치 후보**에서 자산 번호, 제품·버전, CVE와 우선순위를 확인합니다. 관리자와 자산 담당자는 **패치 요청 검토**로 이동해 선택된 자산과 실제 영향, 작업 및 복구 계획을 검토합니다. 검토자는 후보를 조회만 할 수 있습니다.
4. [독립 승인 절차](PATCHES.md)를 따릅니다. 설치 후에는 설치 제품에서 이전 버전을 해제하고 확인한 버전을 추가하세요. 설치 제품이 등록된 자산은 식별 정보 변경과 삭제가 제한됩니다.

공급사와 제품은 영문 대소문자를 구분하지 않고 버전은 구분합니다. 같은 자산에 등록한 여러 제품이 한 CVE에 해당하면 제품별로 표시합니다. 진행 중인 요청은 자산과 CVE마다 하나만 허용합니다.

제품이나 영향 버전을 자동 수집하지 않습니다. 실제 환경의 구성, 배포판별 수정 적용 여부도 검토하세요. 후보 0건은 등록된 일치 항목이 없다는 뜻입니다. CVE 수정 시각이 바뀌면 **공지 재확인 필요**에서 검토하고 현재 영향 버전을 다시 등록하세요. 철회된 CVE는 후보에서 제외합니다.

## SBOM에서 설치 제품 일괄 등록

관리자 또는 자산 담당자가 **자산 관리 → 설치 제품**에서 UTF-8 JSON 파일을 선택하고 **변경 내용 미리보기**를 누릅니다. 최대 2 MiB, 중첩 항목 포함 1,000개를 허용합니다. 문서 전체의 규격 적합성 검증은 하지 않습니다.

| 형식 | 추출 범위와 제품 식별자 |
| --- | --- |
| [CycloneDX](https://cyclonedx.org/docs/1.6/json/) 1.4~1.7 | 최상위 `components`와 그 안의 중첩 `components`에서 `group` 또는 `supplier.name`, `name`, `version` |
| [SPDX](https://github.com/spdx/spdx-spec/blob/v2.3/schemas/spdx-schema.json) 2.2~2.3 | `packages`의 `supplier`에 명시된 조직명(`Organization: ` 뒤의 문자열), `name`, `versionInfo` |

표준 식별자로 바꿀 수 없는 항목은 변환 불가로 집계합니다. 공급사 이름의 공백이나 제품명에 포함된 슬래시 등도 해당합니다. 문서의 구성 요소가 실제 자산에 설치됐는지, 그룹 이름이 공지에서 쓰는 공급사명과 일치하는지 확인하세요. 외부 참조나 의존성 링크는 따라가지 않습니다.

미리보기에는 신규 제품만 표시합니다. 등록할 줄을 검토하고 **검토한 제품 추가**를 선택하세요. 기존 제품과 중복은 추가하지 않습니다. 원문이나 파일명은 보관하지 않습니다. 이전 버전은 자동 제거하지 않으므로 실제 설치 상태에 맞게 해제하세요.

## 기본 우선순위

| 순서 | 분류 |
| --- | --- |
| P1 | CISA KEV 등재 또는 긴급 |
| P2 | 높음 또는 미평가 |
| P3 | 중간 |
| P4 | 낮음 또는 없음 |

표의 순서에 따라 최초로 일치하는 등급을 적용합니다. 미평가 항목은 조기 검토를 위해 P2로 분류합니다. 후보는 같은 등급에서 KEV 등재 항목, CVSS 점수가 큰 항목 순으로 표시합니다. 패치 요청 목록은 진행 여부, 등급, 최근 변경 순입니다. [점검 항목 SLA](MONTHLY.md)는 별도로 유지합니다.

## Jira Cloud와 GitHub Issues

서버 가상환경에서 운영자가 최신 공지 기준으로 승인된 패치 한 건을 선택합니다. 전송 전에 대상과 공개 범위를 확인하세요. 제목은 `[CCE-42] P2 CVE-2099-00001 patch` 형식이며 요청 번호, 우선순위, CVE 번호를 포함합니다. 호스트, IP, 자산 번호, 사용자, 작업·복구 계획과 메모는 보내지 않습니다.

웹 프로세스와 분리된 환경 파일에 1Password 참조를 설정합니다. 각 명령에 필요한 파일만 사용합니다.

| 환경 파일 | 설정 |
| --- | --- |
| `production.env` | 웹과 동일한 DB와 애플리케이션 설정 |
| `github-issues.env` | `CCE_GITHUB_ISSUES_TOKEN`에 대상 저장소 Issues 쓰기 권한이 있는 토큰 참조 |
| `jira-issues.env` | `CCE_JIRA_EMAIL`, `CCE_JIRA_API_TOKEN`, `CCE_JIRA_ISSUE_TYPE_ID`에 전용 계정 이메일, 사이트용 API 토큰, 생성 가능한 이슈 유형 숫자 ID |

먼저 미리보기를 실행합니다. 이 단계에는 전송용 인증 정보가 필요하지 않습니다.

```sh
config="$HOME/.config/cce-platform"
op run --env-file "$config/production.env" -- python -m flask --app app:create_app patch-issue \
  --request-id 42 --provider github --destination example/queue
op run --env-file "$config/production.env" -- python -m flask --app app:create_app patch-issue \
  --request-id 42 --provider jira --destination example.atlassian.net/SEC
```

승인받은 대상에 한해 해당 명령에 `--send`를 추가합니다. 아래 명령은 실제 이슈를 생성합니다.

```sh
op run --env-file "$config/production.env" --env-file "$config/github-issues.env" -- \
  python -m flask --app app:create_app patch-issue --request-id 42 --provider github --destination example/queue --send
op run --env-file "$config/production.env" --env-file "$config/jira-issues.env" -- \
  python -m flask --app app:create_app patch-issue --request-id 42 --provider jira --destination example.atlassian.net/SEC --send
```

[GitHub Issues 생성 API](https://docs.github.com/en/rest/issues/issues#create-an-issue)와 [Jira Cloud 이슈 생성 API](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issues/#api-rest-api-3-issue-post)를 사용합니다. Jira는 [사이트 주소와 이메일·API 토큰 인증](https://developer.atlassian.com/cloud/jira/platform/basic-auth-for-rest-apis/)을 지원합니다. 프로젝트에서 별도 필수 필드를 요구하거나 조직에서 해당 인증을 제한하면 생성이 거절될 수 있습니다. 외부 상태 변경이나 댓글은 동기화하지 않습니다.

### 중복과 복구

- 전송 전에 DB에 대상과 전송 상태를 기록합니다. 같은 패치 요청에서 공급자별로 한 대상에 한 번만 연결합니다. 패치 상세에서 이슈 링크와 상태를 확인하세요.
- 요청 거절 시 원인을 확인한 후 같은 대상으로 다시 실행하세요. 응답 유실이나 불명확한 결과는 중복 방지를 위해 재전송을 막습니다.
- 외부 프로젝트에서 제목과 생성 내역을 확인합니다. 기존 이슈가 있으면 번호를 확인하고 GitHub는 `--send` 대신 `--link 23`, Jira는 `--link SEC-12`로 연결합니다. 전송 중 상태로 중단된 경우 10분 이후에 연결할 수 있습니다. 이 명령은 형식과 대상을 검증하고 로컬 기록만 변경하므로 실제 이슈의 일치 여부는 운영자가 확인합니다. 생성되지 않은 것이 확인된 경우 승인받아 외부에서 수동 발급한 뒤 같은 방법으로 연결합니다.
- 백업 복원 전후에는 외부 발급 기록과 대조하세요. 로컬 전송 기록이 없는 요청을 다시 보내면 같은 이슈가 생성될 수 있습니다.
