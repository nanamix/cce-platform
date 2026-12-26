"""Run legacy FinOps commands through the Rust Collector.

기존 FinOps 명령을 Rust Collector로 실행한다."""

import os
import shutil
from pathlib import Path

import click


def run_collector(*args: str) -> None:
    if os.getenv("TEST_CCE_OPS") == "1":
        binary = str(Path(__file__).resolve().parents[1] / "target/release/cce-ops")
    else:
        binary = os.getenv("CCE_OPS_BIN")
        if binary is None:
            binary = shutil.which("cce-ops")
    if not binary or not os.path.isabs(binary):
        raise click.ClickException(
            "PATH에 cce-ops를 설치하거나 CCE_OPS_BIN에 절대 경로를 지정하세요."
        )
    try:
        # Preserve streams, signals and exit status without a shell.
        # 셸을 거치지 않고 표준 입출력, 시그널과 종료 코드를 유지한다.
        os.execv(binary, [binary, "collect", *args, "--format", "snapshot"])
    except OSError:
        raise click.ClickException(
            "cce-ops 실행 파일의 경로와 실행 권한을 확인하세요."
        ) from None
