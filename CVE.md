# CVE 정보와 증분 갱신

로그인 후 **점검 관리 → CVE 정보**에서 CVE 번호, CVSS 심각도, CISA KEV 등재 여부로 검색합니다. 수정일이 최근인 순서로 한 페이지에 30건씩 표시합니다. CVE 번호를 누르면 NVD 원문이 열립니다. 공개 공지와 내부 점검 결과는 분리하며 자산별 영향이나 조치 상태를 자동 변경하지 않습니다.

[패치 요청과 긴급 알림](PATCHES.md)은 스키마 `0010`부터 사용합니다. 동기화 시 신규 긴급 항목을 발송 대기열에 저장하고 실제 전송은 `cve-notify`에서 처리합니다.

[자산별 패치 후보](PRIORITY.md)는 별도로 등록한 공급사 영향 버전과 설치 제품을 대조합니다. 동기화로 CVE 수정 시각이 바뀌면 공지를 재확인해야 합니다.

## 설치와 첫 동기화

1. 기존 설치는 쓰기 작업을 중지하고 **기존 코드로** [백업·검증](BACKUP.md)을 마친 뒤 [업그레이드 절차](DEPLOYMENT.md)를 따르세요. 스키마 `0009`는 `cve`와 `cve_sync`를 추가합니다.
2. 동기화 프로세스에서 `services.nvd.nist.gov`의 HTTPS 443 연결을 허용합니다. 선택 사항인 `CCE_NVD_API_KEY`는 저장소 밖의 동기화 전용 환경 파일에 1Password 참조로만 둡니다. 키 없이도 사용할 수 있습니다.
3. 웹과 같은 DB를 선택하고 서버 가상환경에서 한 번 실행합니다.

```sh
config="$HOME/.config/cce-platform"
op run --env-file "$config/production.env" -- python -m flask --app app:create_app cve-sync
```

최초 실행은 **최근 30일간 수정된 CVE**를 수집합니다. 이전 기록도 필요하면 UTC 기준 날짜를 지정합니다. 기존 데이터는 유지합니다. 긴 기간을 지정하면 API 요청과 임시 저장 공간이 늘어납니다.

```sh
op run --env-file "$config/production.env" -- python -m flask --app app:create_app cve-sync --since 2025-01-01
```

성공하면 신규 건수 `added`, 변경 건수 `updated`, 조회 종료 시각 `through`를 출력합니다. 감사 이력에 `cve_sync`를 기록합니다. 화면에는 동기화한 수정일 범위와 마지막 성공 시각을 한국 시간으로 표시합니다. 조회 종료 시각이 24시간 이상 지나면 경고가 나타납니다.

## 반복 실행

아래 명령은 선택한 API 키와 함께 즉시 실행하고 완료 후 6시간마다 반복합니다. 키가 없으면 두 번째 환경 파일을 생략하세요. 반복 간격의 최솟값은 2시간입니다. 한 DB에 한 프로세스만 운영하세요.

```sh
op run --env-file "$config/production.env" --env-file "$config/nvd.env" -- \
  python -m flask --app app:create_app cve-sync --every-hours 6
```

Docker에서는 설치 때 사용한 Compose 파일 조합을 유지하고 별도 일회성 컨테이너를 실행합니다. 키가 없으면 두 번째 환경 파일과 `-e CCE_NVD_API_KEY`를 생략합니다.

```sh
op run --env-file "$config/compose.env" --env-file "$config/nvd.env" -- \
  docker compose run --rm -T -e CCE_NVD_API_KEY web python -m flask --app app:create_app cve-sync
```

설치와 웹 기동만으로는 외부 요청이나 반복 실행을 시작하지 않습니다. 기존 스케줄러를 사용한다면 단일 실행 명령을 등록하고 실패 종료 코드와 최종 성공 시각을 감시하세요.

## 데이터 범위와 장애 처리

- [NVD CVE API 2.0](https://nvd.nist.gov/developers/vulnerabilities)의 수정일 조건을 사용합니다. 이후 실행은 마지막 성공 기준 시각보다 2시간 앞에서 다시 시작합니다. 최대 119일 단위, 요청당 최대 500건으로 나눕니다. 요청 사이에는 키 없이 13초, 키가 있으면 6초를 기다립니다. [NVD 이용 안내](https://nvd.nist.gov/developers/start-here)를 참고하세요.
- 저장 항목은 CVE 번호, NVD 상태, 공개·수정 시각, CVSS 버전·점수·심각도와 NVD에서 제공한 KEV 등재일입니다. CVSS는 4.0, 3.1, 3.0, 2.0 순으로 선택하고 같은 버전에서는 Primary를 우선합니다. 점수가 없으면 미평가로 표시합니다. 철회된 항목은 기록을 유지하고 기존 점수와 등재일을 지웁니다.
- NVD 요청에는 날짜와 페이지 조건, 선택한 API 키 헤더만 사용합니다. 자산 목록, XML과 사용자 검색어는 동기화 요청에 포함되지 않습니다. 웹 검색은 내부 DB를 읽습니다.
- 모든 페이지를 받은 뒤 한 트랜잭션에서 데이터와 기준 시각을 반영합니다. 시간 초과, HTTP 오류, 중복 페이지, 수집 도중 전체 건수 변화, 동시 갱신 충돌 또는 DB 오류가 발생하면 실행을 중단합니다. 원인을 확인하고 재실행하면 마지막 정상 기준 시각부터 다시 수집합니다. 429 응답은 호출 빈도와 다른 수집 프로세스를 확인한 뒤 대기하고 재시도합니다.
- 백업과 DB 이전에는 CVE 정보와 동기화 시각이 포함됩니다. 이전 버전으로 복구할 때는 해당 버전의 백업과 키를 함께 사용합니다. 스키마 0008로 내리면 CVE 정보와 동기화 시각이 삭제됩니다.

This product uses data from the NVD API but is not endorsed or certified by the NVD.
