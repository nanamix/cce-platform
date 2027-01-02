# CCE REST API v1

아래 사용자용 경로는 웹과 같은 계정, MFA, 세션 쿠키, 로그인 시도 제한과 권한을 사용합니다. 운영에서는 서버 인증서를 검증하는 HTTPS 클라이언트를 사용하세요. 응답과 쿠키를 로그에 남기지 마세요.

브라우저에서 [SSO 로그인](SSO.md)을 완료한 뒤 같은 세션으로 이 API를 사용할 수 있습니다. 공급자가 발급한 토큰을 CCE API에 직접 제출하는 방식은 지원하지 않습니다.

## 로그인과 로그아웃

1. `GET /api/v1/session` 응답의 `csrf_token`과 세션 쿠키를 보관합니다. 이 요청은 인증 전에도 가능합니다.
2. 같은 쿠키로 `POST /api/v1/session`을 호출합니다. JSON 본문에 문자열 `username`, `password`, 인증기를 등록했다면 문자열 `otp`도 보냅니다. 모든 POST·DELETE에 `X-CSRFToken` 헤더를 넣고 HTTPS에서는 같은 출처의 `Referer`를 전송합니다.
3. 성공 시 200과 함께 `username`, `role`, 새 `csrf_token`이 반환됩니다. 이후 새 쿠키와 새 토큰을 사용하세요. 토큰 만료 시 GET으로 갱신합니다.
4. `DELETE /api/v1/session`으로 로그아웃하면 204가 반환됩니다. 클라이언트에서도 쿠키와 토큰을 폐기합니다.

## 조회

모든 경로의 접두사는 `/api/v1`입니다. 목록에 `?page=1&per_page=20`을 지정할 수 있습니다. 페이지 범위는 1~1,000,000, 페이지 크기는 1~100입니다. 목록 응답 필드는 `items`, `page`, `per_page`, `total`입니다.

| GET 경로 | 범위 |
|---|---|
| `/reports`, `/reports/{id}` | 본인 보고서. 관리자와 검토자는 전체 조회 가능 |
| `/findings`, `/findings/{id}` | 배정받은 조치. 관리자와 검토자는 전체 조회 가능 |
| `/checklists`, `/checklists/{id}` | 로그인 사용자에게 기준 버전 공개. 상세의 연결 목록은 확정 후 공개 |
| `/assets` | 관리자와 자산 담당자에게 ID, 플랫폼, 호스트 이름, IP 제공 |

조치 목록과 상세의 `due`는 조치 예정일, `sla_due`는 [SLA 기한](MONTHLY.md)입니다. 두 필드 모두 한국 날짜 `YYYY-MM-DD`로 표시하며 미지정 시 `null`입니다.

보고서 시각은 UTC로 표시합니다. 상세의 `results`에는 항목 ID와 결과가 포함됩니다. XML 원문, 설명, 상세 데이터 및 첨부 증적은 반환하지 않습니다. `controls_applied`가 참인 보고서는 `controls`에 통제별 연결 코드와 `verdict`가 포함됩니다. `weak`, `good`, `review`의 기준은 [점검 결과 해석](README.md#컴플라이언스-기준-관리)을 참고하세요.

## 보고서 등록

검토자를 제외한 로그인 사용자가 `POST /api/v1/reports`에 `multipart/form-data`를 전송합니다. 요청 전체 크기 제한은 5 MiB입니다.

| 필드 | 값 |
|---|---|
| `system` | 필수. linux, windows, nginx, apache, db, docker, k8s 중 하나 |
| `report_file` | 필수. .csv, .xlsx, .xml 중 한 파일. 기존 `xml_file` 필드도 지원하며 두 필드를 함께 보내면 400을 반환합니다. |
| `checklist_id` | 선택. 같은 플랫폼의 점검 기준 ID |
| `checked_at` | 선택. 한국 시간 기준 실제 점검 일시 `YYYY-MM-DDTHH:MM:SS` |

성공 시 201, 상세 경로를 담은 `Location` 헤더와 아래 형태의 JSON을 반환합니다. 같은 파일을 다시 제출하면 별도 보고서로 등록되므로 응답이 끊겼을 때는 목록을 먼저 확인하세요.

```json
{"id": 12, "controls_applied": true}
```

잘못된 입력이나 CSRF 오류는 400, 인증 실패는 401, 권한 부족은 403, 없거나 조회 범위를 벗어난 상세는 404, 크기 초과는 413, 잘못된 본문 형식은 415입니다. 로그인 제한은 429와 `Retry-After` 초 단위로 안내합니다.

## 전용 에이전트

[자산과 기준에 한정된 키](OPERATIONS.md)로 HTTPS 요청의 `Authorization` 헤더에 Bearer 인증을 사용합니다. 아래 두 경로는 세션 쿠키로 인증할 수 없습니다. 에이전트 키로 사용자용 API를 호출할 수 없습니다.

- `GET /api/v1/agent/schedule`은 등록 시각 `started`, 마지막 점검 시각 `last_checked`, 주기 `hours`, 다음 기한 `due`를 반환합니다. 시각은 UTC `YYYYMMDDTHHMMSSZ`이며 최초 점검 전에는 `last_checked`가 null입니다.
- `POST /api/v1/agent/reports`는 `Content-Type: application/xml`, UTC 실제 점검 시각 `X-Checked-At`과 5 MiB 이하 XML 본문을 받습니다. 플랫폼과 기준은 등록 정보에서 결정합니다. 성공 시 201, 마지막 보고서와 같은 시각·동일 바이트의 재전송은 200입니다.
- 키가 없거나 만료되면 401입니다. 등록 전·미래 시각은 400입니다. 자산 불일치·모호한 연결·이전 결과·같은 시각의 다른 본문은 409입니다.

## 상태 확인

인증 없이 `GET /healthz`를 호출할 수 있습니다. DB의 Alembic 버전이 현재 코드와 일치하면 200과 `{"status":"ok"}`, DB 연결 실패 또는 버전 불일치 시 503과 `{"status":"unavailable"}`을 반환합니다. 파일 쓰기와 암호화 키 복구 가능성은 별도로 점검하세요.
