# CCE Platform Desktop 처음 설치하기

개인 PC 한 대에 설치해 브라우저에서 대시보드를 여는 방법입니다. Python, Docker, 별도 DB나 AWS 계정은 필요 없습니다. 처음 설치하는 분은 백업이나 DB 이전 작업 없이 **1단계**부터 시작하세요.

회사에서 접속 주소와 계정을 받았다면 해당 주소에서 [로그인](USER_GUIDE.md#로그인과-역할)하세요. Desktop은 이 PC에 별도 계정과 데이터를 만들며 회사 서버와 동기화하지 않습니다.

## 1. 내 PC에 맞는 파일 받기

[GitHub에서 CCE Platform Desktop v0.3.0 열기](https://github.com/nanamix/cce-platform/releases/tag/desktop-v0.3.0) → **Assets**를 펼치세요. 아래 표에서 **설치 파일 하나**와 **그 이름 끝에 `.sha256`이 붙은 파일 하나**를 같은 폴더에 저장하세요. 파일 이름은 그대로 두세요. `Source code`와 `cce-ops`는 건너뛰세요.

| 내 PC에서 확인할 항목 | 설치 파일 이름 끝부분 |
|---|---|
| Mac의  → 이 Mac에 관하여 → 칩이 Apple M 시리즈 | `darwin-arm64.pkg` |
| Mac의  → 이 Mac에 관하여 → 프로세서가 Intel | `darwin-x86_64.pkg` |
| Windows 설정 → 시스템 → 정보 → 시스템 종류가 x64 | `win32-x86_64.exe` |
| Ubuntu 24.04 터미널에서 `dpkg --print-architecture` 결과가 `amd64` | `linux-x86_64.deb` |
| 같은 명령의 결과가 `arm64` | `linux-arm64.deb` |

## 2. 파일 확인 후 설치하기

본인 운영체제에 해당하는 항목 하나만 따라 하세요. 체크섬이 다르거나 확인에 실패하면 설치를 멈추고 파일 두 개의 버전과 이름을 확인하세요.

### macOS

1. **터미널**을 열고 아래 명령을 실행하세요. 다운로드 폴더에 저장한 Apple Silicon용 예시입니다. Intel Mac은 `arm64`를 `x86_64`로 바꾸세요.

   ```sh
   cd ~/Downloads
   shasum -a 256 -c cce-platform-0.3.0-darwin-arm64.pkg.sha256
   ```

2. 결과가 `OK`이면 Finder에서 **다운로드**를 열어 `.pkg`를 더블클릭하세요. 설치 안내에 따라 **계속 → 설치**를 선택하세요. macOS가 인증을 요청하면 Mac 계정으로 승인하세요.
3. Finder → **응용 프로그램 → CCE Platform**을 열고 3단계로 이동하세요.

> [!WARNING]
> macOS 설치 파일은 아직 서명·공증 전이라 실행이 제한될 수 있습니다. 체크섬은 파일 일치 여부만 확인합니다. 설치가 차단되면 경고 문구를 확인하고, 회사 PC에서는 IT 담당자에게 설치 승인을 요청하세요. 시스템 보안 설정을 끄지 마세요.

### Windows x64

1. 파일 두 개가 있는 폴더에서 주소 표시줄에 `powershell`을 입력하고 Enter를 누르세요. 아래 두 명령을 실행하세요.

   ```powershell
   Get-FileHash .\cce-platform-0.3.0-win32-x86_64.exe -Algorithm SHA256 | Format-List Hash
   Get-Content .\cce-platform-0.3.0-win32-x86_64.exe.sha256
   ```

2. 첫 결과의 Hash와 두 번째 결과 맨 앞의 64자 값이 같은지 확인하세요. 영문 대소문자는 무시해도 됩니다.
3. `.exe`를 더블클릭해 설치를 마친 뒤 **시작 → CCE Platform**을 여세요. 조직 정책으로 차단되면 IT 담당자에게 문의하세요.

### Ubuntu 24.04

1. 두 파일이 있는 폴더에서 **터미널에서 열기**를 선택하세요. 아래는 amd64용입니다. ARM64에서는 두 명령 모두 `x86_64`를 `arm64`로 바꾸세요.

   ```sh
   sha256sum -c cce-platform-0.3.0-linux-x86_64.deb.sha256
   ```

2. 결과가 `OK`일 때만 설치하세요. 필요한 라이브러리를 받으려면 네트워크 연결이 필요할 수 있습니다.

   ```sh
   sudo apt install ./cce-platform-0.3.0-linux-x86_64.deb
   ```

3. 앱 메뉴에서 **CCE Platform**을 실행하거나 터미널에서 `cce-platform`을 입력하세요.

## 3. 처음 실행하고 로그인하기

앱에서 암호 두 개를 직접 만듭니다. 미리 정해진 기본 비밀번호는 없습니다.

| 화면 | 입력할 내용 | 다음에 사용하는 곳 |
|---|---|---|
| **내 보고서 보호하기** | 잠금 암호를 15자 이상으로 정하고 두 번 입력 | 앱을 열 때 |
| **관리자 계정 만들기** | 잠금 암호와 다른 비밀번호를 15~256자로 정하고 두 번 입력 | 브라우저 로그인 |

1. **다음 → 관리자 설정**을 눌러 두 번째 화면까지 입력한 뒤 **설정 완료하고 대시보드 열기**를 누르세요.
2. 브라우저에서 아이디에 `admin`, 비밀번호에 **두 번째로 만든 관리자 비밀번호**를 입력하세요.
3. **대시보드에 로그인하면 설치 완료입니다.** 처음에는 자산과 보고서가 비어 있어도 정상입니다. [첫 보고서 등록](USER_GUIDE.md#첫-보고서-등록)에서 연습을 이어가세요.

잠금 암호는 안전한 곳에 따로 보관하세요. 잊어버리면 관리자 비밀번호로도 암호화된 보고서를 복구할 수 없습니다.

## 4. 종료하고 다시 열기

작업을 저장하고 앱 창에서 **앱 종료**를 눌러 확인하세요. 브라우저 탭만 닫으면 앱은 계속 실행됩니다. 다음에는 **CCE Platform → 잠금 해제 → 브라우저 로그인** 순서로 사용하세요.

## 막히는 경우

| 상황 | 확인할 내용 |
|---|---|
| 체크섬 명령에서 파일을 찾을 수 없음 | 같은 폴더에 설치 파일과 체크섬이 모두 있는지, 이름에 `(1)`이 붙었는지 확인하세요. |
| 브라우저가 열리지 않음 | 앱에서 **브라우저에서 다시 열기**를 누르거나 표시된 `127.0.0.1` 주소를 포트까지 복사하세요. 앱 창은 열어 두세요. |
| 처음부터 잠금 해제 화면이 나옴 | 기존 데이터가 있는 상태입니다. 파일을 지우지 말고 기존 잠금 암호와 사용자 계정을 확인하세요. |
| 브라우저 로그인 실패 | 아이디는 소문자 `admin`입니다. 두 번째로 만든 비밀번호를 사용하세요. |

## 기존 사용자의 업데이트와 백업

업데이트 전에 앱을 종료하고 아래 폴더 전체를 안전한 위치에 복사하세요. 복구하려면 원래 잠금 암호와 해당 폴더의 `keys.enc`가 모두 필요합니다. SQLite 파일 전체가 암호화되지는 않습니다. 새 버전을 실행하면 DB 구조가 자동으로 변경될 수 있습니다.

| 운영체제 | 사용자 데이터 폴더 |
|---|---|
| macOS | `~/Library/Application Support/CCE Platform` |
| Windows | `%LOCALAPPDATA%\CCE Platform` |
| Ubuntu | `$XDG_DATA_HOME/cce-platform` 또는 `~/.local/share/cce-platform` |

## 기존 버전 0.1.0 첫 실행

1. 터미널에 15자 이상의 잠금 암호를 두 번 입력한다. 입력 문자는 표시되지 않는다. 암호는 별도로 안전하게 보관한다.
2. 웹 로그인용 admin 비밀번호를 별도로 설정한다. 기본 브라우저가 열리지 않으면 터미널의 127.0.0.1 주소를 연다.
3. admin으로 로그인한다. 브라우저를 닫아도 서버는 계속 실행된다. 터미널에서 Ctrl+C로 종료한다.

## 빌드

각 대상 OS에서 Python 3.12 가상환경을 활성화한다. macOS는 pkgbuild, Ubuntu는 dpkg-deb, Windows는 PATH에 Inno Setup 6의 ISCC가 필요하다.

```sh
python -m pip install -r requirements-desktop.txt
python desktop.py --smoke-test
python scripts/package_desktop.py
```

빌드는 임시 폴더에서 번들 실행 파일로 초기화와 재실행, 상태·로그인·정적 파일 응답을 검사하고 `target/desktop/`에 설치 파일과 SHA-256을 만든다. GitHub Actions에서 **CCE Platform installers**를 수동 실행하거나 desktop-v로 시작하는 태그를 푸시하면 각 러너의 Artifacts에서 받을 수 있다.
