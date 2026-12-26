"""Forward legacy agent invocations to the Rust executable.

기존 XML 제출 명령을 Rust 실행 파일에 전달한다."""

import os
import shutil
import sys


def main():
    binary = os.environ.get("CCE_OPS_BIN")
    if binary is None:
        binary = shutil.which("cce-ops")
    if not binary or not os.path.isabs(binary):
        sys.exit("PATH에 cce-ops를 설치하거나 CCE_OPS_BIN에 절대 경로를 지정하세요.")
    try:
        # Preserve process signals and pass each argument without shell expansion.
        # 프로세스 신호를 유지하고 셸 확장 없이 각 인수를 그대로 전달한다.
        os.execv(binary, [binary, "agent", *sys.argv[1:]])
    except OSError:
        sys.exit("cce-ops 실행 파일의 경로와 실행 권한을 확인하세요.")


if __name__ == "__main__":
    main()
