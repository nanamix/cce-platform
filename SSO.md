# CCE 통합 로그인 운영 가이드

## 1. 서비스와 공급자 준비

[기존 설치와 복구](DEPLOYMENT.md)에 따라 데이터 백업 후 SSO가 추가된 0008 이상으로 최신 스키마를 적용합니다. 기존 CCE 관리자 로그인과 MFA를 먼저 확인합니다. 활성화할 공급자마다 서버용 웹 앱을 등록하고 Authorization Code 방식과 정확한 콜백 주소를 설정합니다.

| 공급자 | 설정 이름 | 콜백 경로 | 앱 등록 시 확인할 항목 |
|---|---|---|---|
| [Google](https://developers.google.com/identity/openid-connect/openid-connect) | google | `/sso/google/callback` | 웹 애플리케이션 OAuth 클라이언트와 사용 가능한 동의 화면 |
| [Microsoft Entra ID](https://learn.microsoft.com/en-us/entra/identity-platform/v2-protocols-oidc) | microsoft | `/sso/microsoft/callback` | 단일 테넌트 Web 앱. 애플리케이션 ID와 디렉터리의 테넌트 UUID 사용 |
| [GitHub](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps) | github | `/sso/github/callback` | 전용 OAuth App. [인증 사용자 조회](https://docs.github.com/en/rest/users/users#get-the-authenticated-user)의 숫자 ID로 연결. 저장소 접근 권한 요청 없음 |
| [LinkedIn](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2) | linkedin | `/sso/linkedin/callback` | Sign In with LinkedIn using OpenID Connect 제품 활성화. [Discovery 문서](https://www.linkedin.com/oauth/.well-known/openid-configuration)의 발급자 사용 |
| [AWS Cognito](https://docs.aws.amazon.com/cognito/latest/developerguide/authorization-endpoint.html) | cognito | `/sso/cognito/callback` | User Pool 도메인, 시크릿이 있는 웹 앱 클라이언트, 코드 흐름, openid 범위와 허용된 공급자 설정 |
| [범용 OIDC](https://openid.net/specs/openid-connect-core-1_0.html) | oidc | `/sso/oidc/callback` | 신뢰하는 발급자 하나. Discovery, HTTPS, RS256, 공개 키 ID, nonce, S256 PKCE 및 client_secret_basic 또는 client_secret_post 지원 필요 |

예를 들어 서비스 주소가 `https://cce.example.org`이면 Google 콜백은 `https://cce.example.org/sso/google/callback`입니다. 포트가 있으면 포트까지 등록합니다. 와일드카드와 마지막 슬래시는 사용하지 않습니다. 사용자 브라우저에서 서비스 주소에 접속할 수 있어야 합니다.

## 2. 서버 설정

저장소 밖의 환경 파일에는 인증 정보 대신 1Password 필드 참조를 둡니다. 아래 예시는 Google 한 개를 활성화할 때의 추가 설정입니다. 앱 시작 시 기존 운영 설정도 함께 주입합니다.

```dotenv
CCE_SSO_ORIGIN=https://cce.example.org
CCE_SSO_PROVIDERS=google
CCE_SSO_GOOGLE_CLIENT_ID=op://CCE/google/client-id
CCE_SSO_GOOGLE_CLIENT_SECRET=op://CCE/google/client-secret
```

- 여러 공급자를 켜려면 `CCE_SSO_PROVIDERS=google,microsoft,github,linkedin,cognito,oidc`처럼 쉼표로 구분합니다. 사용할 공급자만 넣으세요.
- 각 공급자마다 `CCE_SSO_<이름 대문자>_CLIENT_ID`와 `CCE_SSO_<이름 대문자>_CLIENT_SECRET`을 설정합니다. 예를 들어 GitHub는 `CCE_SSO_GITHUB_CLIENT_ID`와 `CCE_SSO_GITHUB_CLIENT_SECRET`입니다.
- Microsoft에는 `CCE_SSO_MICROSOFT_TENANT_ID`를 추가합니다. common, organizations와 복수 테넌트는 허용하지 않습니다.
- Cognito에는 `CCE_SSO_COGNITO_ISSUER`로 [사용자 풀 발급자](https://docs.aws.amazon.com/cognito/latest/developerguide/federation-endpoints.html)를 지정합니다. 예시는 `https://cognito-idp.ap-northeast-2.amazonaws.com/ap-northeast-2_Example`입니다. 관리형 로그인 도메인과 발급자 주소를 구분하세요. 이 구현은 amazonaws.com의 기존 및 issuer-cognito-idp 형식을 허용합니다.
- 범용 OIDC에는 `CCE_SSO_OIDC_ISSUER`로 Discovery 문서의 issuer와 정확히 같은 주소를 설정합니다. 서버는 해당 발급자가 지정한 인증·토큰·키 URL을 신뢰합니다. 운영자가 검토한 HTTPS 발급자만 등록하고 외부 통신 대상을 제한하세요. URL에 사용자 정보, 쿼리, 프래그먼트를 넣지 않습니다.
- `CCE_SSO_ORIGIN`은 경로 없는 HTTPS 주소입니다. `CCE_HOST`에 같은 호스트를 포트 없이 설정합니다. 기본 포트 443은 생략하세요. 로컬 HTTP 개발 서버에서는 SSO를 끄고 테스트하세요. 고정 `CCE_SECRET_KEY`, 보고서 키 및 운영 MFA 키는 워커마다 동일해야 합니다.

Docker는 위 변수를 웹 컨테이너에 전달합니다. [설치 가이드](DEPLOYMENT.md)의 compose.env에 설정을 추가하고 웹 이미지를 다시 빌드한 후 마이그레이션을 적용하세요. 운영 중인 환경은 쓰기를 중지하고 백업한 뒤 변경합니다. 구성 검사에는 환경 값이 출력되지 않는 `docker compose config --quiet`를 사용합니다.

## 3. 사용자 연결과 확인

1. CCE 계정으로 로그인한 후 상단 **내 SSO 연결**에서 공급자 옆 **연결하기**를 누릅니다.
2. 본인의 외부 계정을 선택합니다. 돌아온 화면에서 선택한 공급자와 식별자 끝부분을 확인합니다. CCE 비밀번호와 필요한 경우 현재 CCE 인증기 코드로 연결을 확정합니다. 로그인에 사용한 코드가 이미 소모되었다면 다음 코드를 사용하세요.
3. 로그아웃한 뒤 해당 공급자 버튼으로 다시 로그인합니다. CCE에서 요구하는 추가 인증은 그대로 진행합니다. 연결 전과 같은 권한으로만 보고서와 자산이 보이는지 확인하세요.
4. 연결하지 않은 외부 계정과 잘못된 인증기 코드로는 접근할 수 없어야 합니다. 브라우저 하나에서 인증을 여러 번 시작하면 최신 요청만 이어갈 수 있습니다.

각 공급자에서 외부 계정과 CCE 계정은 일대일로 연결합니다. 이메일 주소와 로그인 이름으로 권한을 결정하지 않습니다. 그룹 매핑은 [운영 가이드](docs/ROADMAP.md)에 따라 명시적으로 설정할 때만 적용합니다. GitHub 외에는 ID 토큰의 발급자와 subject를 기준으로 연결합니다. [코드 교환 보호](https://www.rfc-editor.org/rfc/rfc9700.html)를 위해 요청마다 state와 PKCE를 생성하며 OIDC는 nonce도 검증합니다. 서버는 외부 액세스·갱신·ID 토큰을 영속 저장하지 않습니다.

## 4. 해제와 장애 대응

- 사용자는 **내 SSO 연결 → 연결 해제**에서 본인 확인 후 연결을 끊습니다. 운영자는 신원과 권한을 확인한 후 아래 명령으로 한 사용자의 특정 연결을 해제할 수 있습니다.
- 외부 서비스의 로그아웃·앱 동의 해제와 CCE 로그아웃은 독립적입니다. 공급자를 비활성화하면 해당 경로에서 시작된 SSO 세션은 다음 보호 요청에서 거부됩니다. 기존 연결은 남으므로 영구 회수 시 개별 해제하세요.
- 공급자 장애 시 CCE 로컬 로그인과 MFA로 접근합니다. Discovery, 콜백 URL, TLS 인증서, 시간 동기화, 클라이언트 설정과 공급자의 허용된 사용자를 확인하세요. 운영 로그에 코드 또는 토큰을 복사하지 마세요.

```sh
op run --env-file "$HOME/.config/cce-platform/production.env" -- python -m flask --app app:create_app sso-unlink USER google
```
