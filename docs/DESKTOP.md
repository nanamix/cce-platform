# CCE Platform 로컬 설치

개인 PC에서 SQLite로 웹 대시보드를 실행한다. Python과 Docker를 따로 설치할 필요가 없다. Rust 보고서 도구는 [CCE Ops 설치 가이드](INSTALL.md)를 따른다. 서버용 CCE_ 환경 변수는 로컬 실행 시 무시한다.

[CCE Platform Desktop v0.1.0 다운로드](https://github.com/nanamix/cce-platform/releases/tag/desktop-v0.1.0)에서 운영체제와 CPU에 맞는 설치 파일과 같은 이름의 `.sha256` 파일을 받으세요. macOS는 Apple Silicon이면 `darwin-arm64`, Intel이면 `darwin-x86_64`를 선택합니다.

> [!WARNING]
> macOS 설치 파일도 아직 서명·공증 전이라 실행이 제한될 수 있습니다.

| 환경 | 설치 및 실행 | 사용자 데이터 |
|---|---|---|
| macOS arm64, x86_64 | .pkg 설치 후 응용 프로그램 → CCE Platform → CCE Platform.command | `~/Library/Application Support/CCE Platform` |
| Ubuntu 24.04 amd64, arm64 | 다운로드 폴더에서 해당 파일 하나를 `sudo apt install ./파일명.deb`로 설치한 뒤 앱 메뉴 또는 `cce-platform`으로 실행 | `$XDG_DATA_HOME/cce-platform` 또는 `~/.local/share/cce-platform` |
| Windows x64 | 설치용 .exe 실행 후 시작 메뉴 → CCE Platform | `%LOCALAPPDATA%\CCE Platform` |

신뢰할 수 있는 빌드의 .sha256과 대조한다. macOS는 `shasum -a 256 -c 파일명.pkg.sha256`, Linux는 `sha256sum -c 파일명.deb.sha256`, Windows는 PowerShell에서 `Get-FileHash 파일명.exe`로 확인한다.

## GUI 버전 0.2.0 첫 실행

위 다운로드는 기존 0.1.0입니다. 0.2.0 설치 파일을 직접 빌드한 경우 아래 절차를 따르세요. 기존 데이터 폴더를 그대로 사용하므로 이전 앱을 먼저 종료하고 폴더 전체를 백업하세요.

1. macOS 응용 프로그램에서 **CCE Platform.app**을 엽니다. Windows는 시작 메뉴, Ubuntu는 앱 메뉴에서 **CCE Platform**을 선택하세요.
2. **내 보고서 보호하기** 화면에서 15자 이상의 잠금 암호를 두 번 입력하세요. 다음 실행부터는 이 암호로 잠금을 해제합니다. 잊으면 보고서를 복구할 수 없습니다.
3. **관리자 계정 만들기**에서 별도의 비밀번호를 설정하세요. 이전 버전에서 이미 계정을 만들었다면 설정 단계 없이 기존 잠금 암호와 계정을 사용합니다.
4. 브라우저에서 `admin`과 관리자 비밀번호로 로그인하세요. 브라우저가 열리지 않으면 앱 창에서 **브라우저에서 다시 열기**를 누르거나 표시된 주소를 복사하세요.
5. 첫 보고서 안내에서 **자산 관리 → 점검 기준 관리 → XML 업로드** 순서로 진행하세요. [연습용 입력 예시](USER_GUIDE.md#첫-보고서-등록)를 참고하세요.
6. 작업을 저장한 뒤 앱 창에서 **앱 종료**를 선택하고 확인하세요. 브라우저 탭만 닫으면 서버는 계속 실행됩니다.

## 기존 버전 0.1.0 첫 실행

1. 터미널에 15자 이상의 잠금 암호를 두 번 입력한다. 입력 문자는 표시되지 않는다. 암호는 별도로 안전하게 보관한다.
2. 웹 로그인용 admin 비밀번호를 별도로 설정한다. 기본 브라우저가 열리지 않으면 터미널의 127.0.0.1 주소를 연다.
3. admin으로 로그인한다. 브라우저를 닫아도 서버는 계속 실행된다. 터미널에서 Ctrl+C로 종료한다.

한 번에 한 인스턴스만 실행한다. 재실행할 때 잠금 암호로 보고서·MFA·감사 키를 읽는다. 잠금 암호 또는 keys.enc를 잃으면 암호화한 보고서를 복구할 수 없다. SQLite 파일 자체는 암호화되지 않는다. 업데이트 전 앱을 종료하고 데이터 폴더 전체를 안전한 위치에 백업한다. 새 버전 실행 시 DB 마이그레이션이 자동 적용된다.

## 빌드

각 대상 OS에서 Python 3.12 가상환경을 활성화한다. macOS는 pkgbuild, Ubuntu는 dpkg-deb, Windows는 PATH에 Inno Setup 6의 ISCC가 필요하다.

```sh
python -m pip install -r requirements-desktop.txt
python desktop.py --smoke-test
python scripts/package_desktop.py
```

빌드는 임시 폴더에서 번들 실행 파일로 초기화와 재실행, 상태·로그인·정적 파일 응답을 검사하고 `target/desktop/`에 설치 파일과 SHA-256을 만든다. GitHub Actions에서 **CCE Platform installers**를 수동 실행하거나 desktop-v로 시작하는 태그를 푸시하면 각 러너의 Artifacts에서 받을 수 있다.
